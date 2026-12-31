"""What the dashboard pages read and send."""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import (
    CaseStatus,
    CheckResult,
    EventType,
    Outcome,
    PaymentVerdict,
    ReviewSource,
    SummaryProblem,
)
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
    # How many customers those cases are about.
    waiting_customers: int


class ExtraCheckResponse(BaseModel):
    result: CheckResult
    # No if the customer had stopped their payments by then, even if the check was passed.
    went_ahead: bool
    reported_at: datetime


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
    # Empty until the client says how it ended. Only challenged payments can have one.
    extra_check: ExtraCheckResponse | None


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


class UsualPayments(BaseModel):
    """What was usual for the customer when a payment came in.

    Knows what has been marked as fraud since, so it can differ from what the rules saw.
    """

    # In the 90 days before it, without the last 24 hours. Counted up to 1,000.
    payments: int
    # Of those, leaving out fraud. Empty if there is nothing to compare with.
    largest_paise: int | None
    # This payment's amount, compared with that one.
    times_largest: float | None
    # To the same payee, at any time before it.
    payee_payments: int
    payee_fraud: int
    payee_first_paid_at: datetime | None


class TransactionDetail(TransactionSummary):
    payee_id: str | None
    promo_code: str | None
    login_success: bool | None
    ip: str | None
    occurred_at: datetime
    idempotency_key: str
    # Empty for made-up history, which RiskShield never decided on.
    latency_ms: float | None
    reasons: list[DetailedReason]
    facts: list[Fact]
    # Only for payments.
    usual: UsualPayments | None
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
    # Staff can decide until then. Empty for a blocked payment, which doesn't wait for them.
    decide_by: datetime | None
    resolved_by: str | None
    resolved_at: datetime | None
    # Who is working on it now.
    taken_by: str | None


class WaitingCustomer(BaseModel):
    """A customer's open cases, together."""

    customer_id: str
    # The one to open first: the shortest time left, or the longest wait if none was held.
    case_id: UUID
    held: int
    blocked: int
    amount_paise: int
    # The ones that decided the outcomes, each of them once.
    rules: list[str]
    # Since when the first one has been waiting.
    created_at: datetime
    # The shortest time left. Empty if all of them were blocked.
    decide_by: datetime | None
    taken_by: str | None


class CaseNoteResponse(BaseModel):
    id: UUID
    author: str
    body: str
    created_at: datetime


class CaseDetail(BaseModel):
    id: UUID
    status: CaseStatus
    created_at: datetime
    # Staff can decide until then. Empty for a blocked payment, which doesn't wait for them.
    decide_by: datetime | None
    resolved_by: str | None
    resolved_at: datetime | None
    # When the payment system first got a final answer, and whether it may send the money.
    answered_at: datetime | None
    go_ahead: bool | None
    # Who is working on it now, and when it is free again unless they add a note.
    taken_by: str | None
    taken_until: datetime | None
    transaction: TransactionDetail
    # Whether the customer's payments are stopped now. If so, a held payment can't be approved.
    payments_stopped: bool
    notes: list[CaseNoteResponse]
    # How many of the customer's cases are open, also if there are too many to list below.
    open_cases: int
    # The customer's other cases: open ones by time left, then those that were closed lately.
    others: list[CaseSummary]


class CaseNoteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: NoteText


MOST_TOGETHER = 100


class CasesReject(BaseModel):
    """Only those that staff have seen, so one that has just come in isn't rejected too."""

    model_config = ConfigDict(extra="forbid")

    case_ids: Annotated[list[UUID], Field(min_length=1, max_length=MOST_TOGETHER)]


class CasesRejected(BaseModel):
    rejected: list[UUID]
    # Someone has just decided on these, or their time ran out.
    left_out: list[CaseSummary]


class AiSummaryResponse(BaseModel):
    """What Claude wrote about a customer's open cases. It can be wrong."""

    id: UUID
    requested_by: str
    written_at: datetime
    what_happened: str
    unusual: str
    check_first: str
    # Who "payee A" and "device A" are. Claude doesn't know.
    names: dict[str, str]
    # How many payments it is about, and how many were open then.
    payments: int
    open_payments: int
    # Whether other cases are open now.
    out_of_date: bool


class AiSummaryState(BaseModel):
    # Whether staff can ask for one now.
    can_ask: bool
    # Someone has asked, and it is being written.
    waiting: bool
    # Why there is nothing after someone asked.
    problem: SummaryProblem | None
    # The latest one, also while a new one is being written.
    summary: AiSummaryResponse | None


class CaseTake(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Who has it, as shown on the page. Without this, a case that someone has is refused.
    take_over_from: str | None = Field(default=None, max_length=320)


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
