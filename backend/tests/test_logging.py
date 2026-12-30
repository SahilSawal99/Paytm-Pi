import logging

import pytest

from app.core.logging import HideAccountIds, hide_account_ids_in_request_log


@pytest.mark.parametrize(
    ("path", "logged"),
    [
        ("/api/accounts/cust_1/review", "/api/accounts/***/review"),
        ("/api/accounts/cust_1", "/api/accounts/***"),
        ("/api/transactions?customer=cust_1&page=2", "/api/transactions"),
        ("/v1/decisions", "/v1/decisions"),
    ],
)
def test_request_log_hides_account_ids(path: str, logged: str) -> None:
    # The same message and arguments that Uvicorn logs for each request.
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:1", "GET", path, "1.1", 200),
        None,
    )
    assert HideAccountIds().filter(record)
    assert record.getMessage() == f'127.0.0.1:1 - "GET {logged} HTTP/1.1" 200'


def test_the_filter_is_added_once() -> None:
    for _ in range(2):
        hide_account_ids_in_request_log()
    filters = logging.getLogger("uvicorn.access").filters
    assert sum(isinstance(item, HideAccountIds) for item in filters) == 1
