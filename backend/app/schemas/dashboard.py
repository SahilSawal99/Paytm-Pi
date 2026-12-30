"""What the dashboard pages read and send."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.models.enums import CaseStatus, EventType, Outcome, PaymentVerdict, ReviewSource
from app.rules.fields import FieldName, Unit
from app.schemas.common import NoteText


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
    # Empty when nobody has said whether it was fraud. Only payments can have one.
    verdict: PaymentVerdict | None


class Fact(BaseModel):
    name: FieldName
    label: str
    unit: Unit
    value: float | int


class DetailedReason(BaseModel):
    # Both are empty when the customer had stopped their payments, which isn't a rule.
    rule_id: UUID | None
    rule_version: int | None
    rule: str
    outcome: Outcome
    message: str


class CaseLink(BaseModel):
    id: UUID
    status: CaseStatus


class PaymentReviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: PaymentVerdict
    note: NoteText


class PaymentReviewResponse(BaseModel):
    verdict: PaymentVerdict
    source: ReviewSource
    # Only staff who mark a payment directly leave one here.
    note: str | None
    # Empty when the client reported it.
    reviewed_by: str | None
    created_at: datetime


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
    # Newest first. The first one is the verdict that counts.
    reviews: list[PaymentReviewResponse]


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
    # Whether the customer's payments are stopped now. If so, the payment can't be approved.
    payments_stopped: bool
    notes: list[CaseNoteResponse]


class CaseNoteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: NoteText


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
