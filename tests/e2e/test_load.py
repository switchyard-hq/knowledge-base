"""How the service holds up: questions at a fixed rate, first alone, then while the worker is kept busy.

The api and the worker run as processes of their own, as in production. The
model answers at once, so what is measured is this service and its stores.
"""

import multiprocessing
import os
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from statistics import quantiles
from threading import Event, Thread

import httpx
import pytest
import yaml
from conftest import System

from knowledge_base.bootstrap import run_api, run_worker

pytestmark = pytest.mark.load

RATE = float(os.environ.get("LOAD_RATE", "10"))
SECONDS = float(os.environ.get("LOAD_SECONDS", "25"))
FILES = sorted(Path("tests/search/files").iterdir())
QUESTIONS = list(yaml.safe_load(Path("tests/search/questions.yaml").read_text(encoding="utf-8"))["meaning"])


@pytest.fixture
def separate(surroundings: System) -> Iterator[System]:
    context = multiprocessing.get_context("spawn")
    stop = context.Event()
    processes = [context.Process(target=run, args=(surroundings.config, stop)) for run in (run_api, run_worker)]
    for process in processes:
        process.start()
    try:
        surroundings.eventually(surroundings.is_ready, "ready")
        yield surroundings
    finally:
        stop.set()
        for process in processes:
            process.join(30)
        assert [process.exitcode for process in processes] == [0, 0]


@dataclass(frozen=True)
class Outcome:
    """How one question went; late says how far behind the schedule it was sent."""

    status: int
    seconds: float
    late: float


def _ask_at_rate(system: System) -> list[Outcome]:
    """Send questions on a fixed schedule, so that a slow answer does not slow the load down."""
    began = time.perf_counter()

    def ask(number: int) -> Outcome:
        due = began + number / RATE
        time.sleep(max(0.0, due - time.perf_counter()))
        sent = time.perf_counter()
        try:
            status = system.ask(QUESTIONS[number % len(QUESTIONS)]).status_code
        except httpx.TransportError:
            status = 0
        return Outcome(status, time.perf_counter() - due, sent - due)

    with ThreadPoolExecutor(max_workers=64) as pool:
        return list(pool.map(ask, range(int(RATE * SECONDS))))


def _processed(system: System) -> int:
    records = system.admin("GET", "/files?status=ready&limit=200").json()["files"]
    return sum(record["key"].startswith("knowledge/shared/load-") for record in records)


def _keep_busy(system: System, stop: Event) -> None:
    """Upload new files, always a few more than are done."""
    for number in count():
        while number >= _processed(system) + 5:
            if stop.wait(0.2):
                return
        if stop.is_set():
            return
        file = FILES[number % len(FILES)]
        key = f"knowledge/shared/load-{number:04}-{file.name}"
        system.s3.put_object(Bucket=system.config.aws.bucket, Key=key, Body=file.read_bytes())


def _row(name: str, outcomes: list[Outcome]) -> str:
    cuts = quantiles([outcome.seconds * 1000 for outcome in outcomes], n=100)
    good = sum(outcome.status == 200 for outcome in outcomes)
    return f"| {name} | {good} of {len(outcomes)} | {cuts[49]:.0f} ms | {cuts[94]:.0f} ms | {cuts[98]:.0f} ms |"


def test_no_question_fails_while_files_are_processed(separate: System) -> None:
    for file in FILES:
        separate.put(f"knowledge/shared/{file.name}", file.read_bytes())
    alone = _ask_at_rate(separate)

    stop, before, began = Event(), _processed(separate), time.perf_counter()
    uploads = Thread(target=_keep_busy, args=(separate, stop))
    uploads.start()
    try:
        busy = _ask_at_rate(separate)
        files = _processed(separate) - before
        minutes = (time.perf_counter() - began) / 60
    finally:
        stop.set()
        uploads.join()

    print(f"\n{RATE:g} questions a second, {SECONDS:g} s each:\n")  # noqa: T201 - the test's result
    print("| Load | Answered | p50 | p95 | p99 |\n|---|---|---|---|---|")  # noqa: T201
    print(_row("Questions alone", alone))  # noqa: T201
    print(_row(f"With {files / minutes:.0f} files a minute processed", busy))  # noqa: T201
    assert max(outcome.late for outcome in alone + busy) < 1, "the load generator itself fell behind"
    assert {outcome.status for outcome in alone + busy} == {200}
    assert files > 0
