from uuid import UUID

from pydantic import BaseModel

from app.models.enums import Outcome
from app.schemas.common import PaymentTotal


class RuleResult(BaseModel):
    """How the payments that matched a rule turned out, whichever version of it they matched."""

    rule_id: UUID
    name: str
    # What the rule asks for now.
    outcome: Outcome
    enabled: bool
    fraud: int
    genuine: int
    waiting: int


class ResultsResponse(BaseModel):
    payments: int
    # Held or blocked, and not approved later.
    fraud_stopped: PaymentTotal
    # Challenged, and the customer failed the extra check or didn't answer.
    fraud_stopped_by_check: PaymentTotal
    # The others got through. For the second, the client hasn't said how the check ended.
    fraud_passed_check: PaymentTotal
    fraud_check_unknown: PaymentTotal
    fraud_allowed: PaymentTotal
    fraud_approved: PaymentTotal
    # Includes payments that went through and that nobody reported.
    genuine: PaymentTotal
    # Held or blocked, even if staff approved them later. Or stopped by the extra check.
    genuine_stopped: PaymentTotal
    # Held or blocked, and nobody has said what they were. Not counted above.
    waiting: PaymentTotal
    # The same for those that the extra check stopped. They have no case.
    waiting_after_check: PaymentTotal
    # Didn't go ahead because the customer had stopped their payments. Not counted above, because
    # it says nothing about how well the rules work.
    stopped_by_customer: PaymentTotal
    # The part of it that was marked as fraud, which is what stopping saved.
    stopped_by_customer_fraud: PaymentTotal
    # Time to reach a decision, for half and for 99% of payments. Empty without payments.
    half_decided_in_ms: float | None
    almost_all_decided_in_ms: float | None
    rules: list[RuleResult]
