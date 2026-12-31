from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    IPvAnyAddress,
    StrictBool,
    StrictInt,
    StringConstraints,
)

from app.models.enums import CheckResult, EventType, Outcome, PaymentVerdict, StaffDecision

EARLIEST = datetime(2020, 1, 1, tzinfo=UTC)
CLOCK_TOLERANCE = timedelta(minutes=5)


def _sensible_time(value: datetime) -> datetime:
    if not EARLIEST <= value <= datetime.now(UTC) + CLOCK_TOLERANCE:
        raise ValueError("must be after 2020 and not in the future")
    return value.astimezone(UTC)


Reference = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:@-]{1,100}$")]
# Whole paise only: 100.5 and "100" are refused. The limit is ₹1,000 crore.
AmountPaise = Annotated[StrictInt, Field(gt=0, le=10**12)]


class _EventBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: Reference
    device_id: Reference
    occurred_at: Annotated[AwareDatetime, AfterValidator(_sensible_time)]
    ip: IPvAnyAddress | None = None


class PaymentEvent(_EventBase):
    type: Literal[EventType.PAYMENT]
    amount_paise: AmountPaise
    payee_id: Reference


class LoginEvent(_EventBase):
    type: Literal[EventType.LOGIN]
    success: StrictBool


class SignupEvent(_EventBase):
    type: Literal[EventType.SIGNUP]


class PromoEvent(_EventBase):
    type: Literal[EventType.PROMO]
    promo_code: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,50}$")]


DecisionRequest = Annotated[
    PaymentEvent | LoginEvent | SignupEvent | PromoEvent, Field(discriminator="type")
]


class Reason(BaseModel):
    rule: str
    outcome: Outcome
    message: str


class DecisionResponse(BaseModel):
    decision_id: UUID
    outcome: Outcome
    reasons: list[Reason]


class CheckReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_id: UUID
    result: CheckResult


class CheckReportResponse(BaseModel):
    decision_id: UUID
    result: CheckResult
    go_ahead: bool
    reported_at: datetime


class StaffDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_id: UUID


class StaffDecisionResponse(BaseModel):
    decision_id: UUID
    status: StaffDecision
    go_ahead: bool
    # Staff can decide until then.
    decide_by: datetime


class PaymentStopRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: Reference


class PaymentStopConfirmation(BaseModel):
    customer_id: str
    stopped_at: datetime


class PaymentReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_id: UUID
    verdict: PaymentVerdict


class PaymentReportResponse(BaseModel):
    decision_id: UUID
    verdict: PaymentVerdict
    reported_at: datetime
