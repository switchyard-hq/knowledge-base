"""Starts one process: python -m knowledge_base api|worker."""

import argparse
import os
import signal
from pathlib import Path
from threading import Event

from knowledge_base.bootstrap import run_api, run_worker
from knowledge_base.config import load_config
from knowledge_base.logs import set_up_logs

_PROCESSES = {"api": run_api, "worker": run_worker}


def main() -> None:
    """Run the chosen process until SIGTERM or SIGINT."""
    parser = argparse.ArgumentParser(prog="knowledge-base")
    parser.add_argument("process", choices=_PROCESSES)
    process = parser.parse_args().process
    profile = os.environ.get("PROFILE", "local")
    config = load_config(Path("resources/config") / f"configuration-{profile}.yaml")
    set_up_logs(config.log.level)
    stop = Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stop.set())
    _PROCESSES[process](config, stop)


if __name__ == "__main__":
    main()
