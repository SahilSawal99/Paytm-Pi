"""What the dashboard pages read and send."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.models.enums import CaseStatus, EventType, Outcome
from app.rules.fields import FieldName


class OverviewResponse(BaseModel):
    total_events: int
    payments: int
    allowed_payments: int
    # Allowed payments as a share of all payments, or null when there are none.
    approval_rate: float | None
    blocked_amount_paise: int
    # Every open case, whatever the time range.
    open_cases: int


class TransactionSummary(BaseModel):
    decision_id: UUID
    type: EventType
    outcome: Outcome
    customer_id: str
    device_id: str
    amount_paise: int | None
    received_at: datetime


class Fact(BaseModel):
    name: FieldName
    label: str
    unit: Literal["paise", "hours", "count"]
    value: float | int


class DetailedReason(BaseModel):
    rule_id: UUID
    rule_version: int
    rule: str
    outcome: Outcome
    message: str


class CaseLink(BaseModel):
    id: UUID
    status: CaseStatus


class TransactionDetail(TransactionSummary):
    payee_id: str | None
    promo_code: str | None
    login_success: bool | None
    ip: str | None
    occurred_at: datetime
    idempotency_key: str
    latency_ms: float
    reasons: list[DetailedReason]
    facts: list[Fact]
    case: CaseLink | None


class CaseSummary(BaseModel):
    id: UUID
    status: CaseStatus
    outcome: Outcome
    customer_id: str
    amount_paise: int
    # The rule that decided the outcome.
    rule: str
    created_at: datetime
    resolved_by: str | None
    resolved_at: datetime | None


class CaseNoteResponse(BaseModel):
    id: UUID
    author: str
    body: str
    created_at: datetime


class CaseDetail(BaseModel):
    id: UUID
    status: CaseStatus
    created_at: datetime
    resolved_by: str | None
    resolved_at: datetime | None
    transaction: TransactionDetail
    notes: list[CaseNoteResponse]


class CaseNoteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=2000, pattern=r"^[^\x00]*$"
        ),
    ]


class AuditEntry(BaseModel):
    id: UUID
    created_at: datetime
    # Empty when nobody was signed in, such as after a failed login.
    actor: str | None
    action: str
    target_type: str | None
    target_id: UUID | None
    details: dict[str, Any]
    ip: str | None
