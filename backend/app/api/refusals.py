"""Answers that say why something was refused, for the parts of Settings that only admins use."""

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException, Response, status

from app.services.admins import NoLongerAdminError
from app.services.auth import SessionEndedError

Refusals = dict[type[Exception], tuple[int, str]]

# Both are checked before anything else, but may have changed while waiting for another admin.
ADMIN_CHANGES: Refusals = {
    NoLongerAdminError: (403, "Only an admin can do this."),
    SessionEndedError: (401, "Please sign in."),
}


@contextmanager
def explained(refusals: Refusals) -> Iterator[None]:
    try:
        yield
    except tuple(refusals) as error:
        code, detail = refusals[type(error)]
        headers = {"Retry-After": "1"} if code == status.HTTP_429_TOO_MANY_REQUESTS else None
        raise HTTPException(code, detail, headers=headers) from None


def keep_out_of_caches(response: Response) -> None:
    """For answers with a password or a key in them."""
    response.headers["Cache-Control"] = "no-store"
