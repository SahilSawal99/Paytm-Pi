import logging
import re
from datetime import UTC, datetime

PATH_WITH_ID = re.compile(r"^(/api/(?:accounts|devices)/)[^/]+")


class HideIds(logging.Filter):
    """Keep account and device IDs, and anything typed into a search, out of the request log."""

    def filter(self, record: logging.LogRecord) -> bool:
        # Uvicorn logs (client address, method, path with query, HTTP version, status).
        if isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, path, *rest = record.args
            path = PATH_WITH_ID.sub(r"\1***", str(path).partition("?")[0])
            record.args = (client, method, path, *rest)
        return True


def hide_ids_in_request_log() -> None:
    log = logging.getLogger("uvicorn.access")
    if not any(isinstance(existing, HideIds) for existing in log.filters):
        log.addFilter(HideIds())


def log(message: str) -> None:
    """For the programs that run beside the API."""
    print(f"{datetime.now(UTC):%Y-%m-%d %H:%M:%S} UTC  {message}", flush=True)
