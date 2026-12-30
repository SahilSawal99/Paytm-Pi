from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from app.models.enums import AccountVerdict
from app.schemas.common import NoteText


class AccountReviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: AccountVerdict
    note: NoteText


class AccountReviewResponse(BaseModel):
    account_id: str
    verdict: AccountVerdict
    note: str
    reviewed_by: str
    created_at: datetime
    # Only a cleared account has one. After it, the account counts as not reviewed.
    expires_at: datetime | None


class PaymentsAllow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # How staff checked that it was really the customer who asked.
    note: NoteText


class PaymentStopResponse(BaseModel):
    """The customer's payments were stopped, or allowed again."""

    stopped: bool
    # Only there when payments were allowed again.
    note: str | None
    # Empty when the client's app stopped them.
    changed_by: str | None
    created_at: datetime


class AccountFilter(StrEnum):
    ACTIVE = "active"  # received money in the last 24 hours
    MULE = "mule"
    CLEARED = "cleared"
    STOPPED = "stopped"  # the customer's payments are stopped
    ALL = "all"


class AccountSummary(BaseModel):
    account_id: str
    # Empty when nobody has reviewed the account, or a clearing has expired.
    verdict: AccountVerdict | None
    payments_stopped: bool
    senders_24h: int
    received_24h_paise: int
    sent_24h_paise: int
    passed_on_percent_24h: float


class AccountDetail(AccountSummary):
    # Newest first.
    reviews: list[AccountReviewResponse]
    # Newest first.
    payment_stops: list[PaymentStopResponse]


class AccountLink(BaseModel):
    """Another account, and the money that moved between it and this one."""

    account_id: str
    verdict: AccountVerdict | None
    payments: int
    amount_paise: int
    last_moved_at: datetime


class AccountNetwork(BaseModel):
    """At most 50 accounts in all. The totals say how many there really are."""

    senders: list[AccountLink]
    senders_total: int
    receivers: list[AccountLink]
    receivers_total: int
