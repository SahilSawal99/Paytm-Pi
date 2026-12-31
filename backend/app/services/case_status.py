"""Where a case stands. A held payment waits only until its case's decide_by, and nothing has to
happen at that moment. So whether a case has expired is worked out whenever someone asks.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, String, and_, case, func, literal, or_

from app.models import Case
from app.models.enums import CaseStatus

# When the request started. Not good enough after waiting for a lock: see CLOCK.
NOW = func.now()
CLOCK = func.clock_timestamp()


def is_open(now: datetime | ColumnElement[Any] = NOW) -> ColumnElement[bool]:
    """Staff can still decide."""
    return and_(Case.status == CaseStatus.OPEN, or_(Case.decide_by.is_(None), Case.decide_by > now))


def is_expired(now: ColumnElement[Any] = NOW) -> ColumnElement[bool]:
    return and_(Case.status == CaseStatus.OPEN, Case.decide_by <= now)


def current_status(now: ColumnElement[Any] = NOW) -> ColumnElement[str]:
    """Show this instead of Case.status, which never says that a case has expired."""
    return case((is_expired(now), literal(CaseStatus.EXPIRED, String)), else_=Case.status)
