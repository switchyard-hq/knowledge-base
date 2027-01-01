"""Starts one process, or a one-off job: python -m knowledge_base api|worker|check-all."""

import argparse
import os
import signal
from pathlib import Path
from threading import Event

from knowledge_base.bootstrap import run_api, run_check_all, run_worker
from knowledge_base.config import load_config
from knowledge_base.json_logs import set_up_logs

_PROCESSES = {"api": run_api, "worker": run_worker}
_CHECK_ALL_COMMAND = "check-all"


def main() -> None:
    """Run the chosen process until SIGTERM or SIGINT, or the one-off job to its end."""
    parser = argparse.ArgumentParser(prog="knowledge-base")
    parser.add_argument("process", choices=[*_PROCESSES, _CHECK_ALL_COMMAND])
    process = parser.parse_args().process
    profile = os.environ.get("PROFILE", "local")
    config = load_config(Path("resources/config") / f"configuration-{profile}.yaml")
    set_up_logs(config.log.level)
    if process == _CHECK_ALL_COMMAND:
        run_check_all(config)
        return
    stop = Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stop.set())
    _PROCESSES[process](config, stop)


if __name__ == "__main__":
    main()
