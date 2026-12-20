"""Structured JSON logging: one JSON object per line on stdout.

Docker captures stdout, Grafana Alloy ships it to Loki, and Loki can filter
on any field (level, route, status, ...) with the `| json` LogQL parser.
"""

import json
import logging
from datetime import datetime, timezone

from app.config import Settings

# Attributes every LogRecord has; anything else came from `extra=` and is
# copied into the JSON object.
_STANDARD = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {
    "message", "asctime", "taskName", "color_message",
}


class JsonFormatter(logging.Formatter):
    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self.identity = {
            "service": settings.service,
            "version": settings.version,
            "environment": settings.environment,
            "student_name": settings.student_name,
            "student_id": settings.student_id,
        }

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc)
            .isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
            **self.identity,
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD and not key.startswith("_"):
                entry[key] = value
        if record.exc_info:
            entry["error_type"] = record.exc_info[0].__name__
        return json.dumps(entry, default=str, ensure_ascii=False)


def configure_logging(settings: Settings) -> None:
    handler = logging.StreamHandler()
    if settings.log_format == "text":
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    else:
        handler.setFormatter(JsonFormatter(settings))

    # Our loggers and Uvicorn's own loggers all write the same format.
    for name in ("shortlink", "uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers = [handler]
        logger.setLevel(logging.INFO)
        logger.propagate = False
    # The app writes its own request log, so Uvicorn's access log is off.
    logging.getLogger("uvicorn.access").disabled = True
