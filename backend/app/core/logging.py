import logging
import re
from datetime import UTC, datetime

ACCOUNT_PATH = re.compile(r"^(/api/accounts/)[^/]+")


class HideAccountIds(logging.Filter):
    """Keep account IDs, and anything typed into a search, out of the request log."""

    def filter(self, record: logging.LogRecord) -> bool:
        # Uvicorn logs (client address, method, path with query, HTTP version, status).
        if isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, path, *rest = record.args
            path = ACCOUNT_PATH.sub(r"\1***", str(path).partition("?")[0])
            record.args = (client, method, path, *rest)
        return True


def hide_account_ids_in_request_log() -> None:
    log = logging.getLogger("uvicorn.access")
    if not any(isinstance(existing, HideAccountIds) for existing in log.filters):
        log.addFilter(HideAccountIds())


def log(message: str) -> None:
    """For the programs that run beside the API."""
    print(f"{datetime.now(UTC):%Y-%m-%d %H:%M:%S} UTC  {message}", flush=True)
