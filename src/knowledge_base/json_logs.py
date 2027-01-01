"""JSON logs that cannot carry a question, an answer or a file's text.

Libraries put the data they choked on into their errors, so an exception is
logged as its type and where it was raised, never its message.
"""

import json
import logging
import sys
import traceback
from datetime import UTC, datetime
from typing import override

_OWN_LOGGER = "knowledge_base"
# What this service's own log lines may add.
_ALLOWED_FIELDS = ("message_id", "document_id", "by", "results", "status", "found", "files", "duration_ms")


class JsonFormatter(logging.Formatter):
    """Writes one JSON object per line."""

    @override
    def format(self, record: logging.LogRecord) -> str:
        """Return the record as JSON; other libraries' records lose their arguments."""
        own = record.name.startswith(_OWN_LOGGER)
        entry: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage() if own else str(record.msg),
        }
        entry |= {field: getattr(record, field) for field in _ALLOWED_FIELDS if hasattr(record, field)}
        if record.exc_info and record.exc_info[1]:
            error = record.exc_info[1]
            entry["error"] = type(error).__name__
            entry["stack"] = [
                f"{frame.filename}:{frame.lineno} {frame.name}" for frame in traceback.extract_tb(error.__traceback__)
            ]
        return json.dumps(entry, ensure_ascii=False)


def set_up_logs(level: str) -> None:
    """Send every logger's records to stdout as JSON."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.WARNING, handlers=[handler], force=True)
    logging.getLogger(_OWN_LOGGER).setLevel(level.upper())
