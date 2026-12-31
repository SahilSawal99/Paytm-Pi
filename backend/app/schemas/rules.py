from datetime import datetime
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.enums import EventType, Outcome, RuleCategory, RuleChangeStatus
from app.models.rules import MAX_REASON
from app.rules.conditions import HAS_LIMIT, Condition, ConditionGroup, Operator, Value
from app.rules.fields import RULE_FIELDS, FieldName, Number, Unit
from app.schemas.common import PaymentTotal, TimeRange

ONE_LINE = r"^[^\x00-\x1F\x7F]*$"
Reason = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_REASON, pattern=ONE_LINE),
]


class RuleLogic(BaseModel):
    """The part of a rule that decides."""

    model_config = ConfigDict(extra="forbid")

    event_type: EventType
    condition: ConditionGroup
    # Allow is what happens when nothing matches. As a rule it could never win.
    outcome: Literal[Outcome.CHALLENGE, Outcome.HOLD, Outcome.BLOCK]

    @model_validator(mode="after")
    def fields_exist_for_event_type(self) -> Self:
        for condition in self.condition.conditions:
            if self.event_type not in RULE_FIELDS[condition.field].event_types:
                raise ValueError(f"{condition.field} is not available for {self.event_type} events")
        return self


class RuleContent(RuleLogic):
    """What an admin can edit."""

    name: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=ONE_LINE),
    ]
    category: RuleCategory


class ChangeOptions(BaseModel):
    """How to make a change to a rule."""

    # Needed if another admin has to approve the change.
    reason: Reason | None = None
    # Don't wait for that. The change stays marked until another admin has looked at it.
    apply_now: bool = False


class RuleCreate(RuleContent, ChangeOptions):
    enabled: bool = True


class RuleUpdate(RuleContent, ChangeOptions):
    # The version being edited. Refused if someone else has changed the rule since.
    version: Annotated[int, Field(ge=1)]


class RuleStatusUpdate(ChangeOptions):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


class RuleReplay(RuleLogic):
    # The saved rule this would replace. Leave out for a new rule.
    rule_id: UUID | None = None
    range: TimeRange = TimeRange.WEEK


class RuleTestRequest(RuleReplay):
    # With false, this shows what happens without the saved rule.
    enabled: bool = True


class OutcomeChange(BaseModel):
    before: Outcome
    after: Outcome
    events: int
    amount_paise: int


class RuleTestExample(BaseModel):
    decision_id: UUID
    customer_id: str
    amount_paise: int | None
    received_at: datetime
    before: Outcome
    after: Outcome


class RuleTestVerdicts(BaseModel):
    """How the payments turned out. Those that went through count as genuine until reported."""

    matched_fraud: int
    matched_genuine: int
    # Held or blocked at the time, and nobody has said what they were.
    matched_waiting: int
    # Went through at the time, but would have been held or blocked.
    fraud_stopped: PaymentTotal
    genuine_stopped: PaymentTotal
    # Held or blocked at the time, but would have gone through.
    fraud_released: PaymentTotal


class RuleTestResponse(BaseModel):
    """What a rule would have done, compared with the decisions made at the time."""

    checked: int
    # Older events that were decided before the facts this rule uses existed.
    skipped: int
    matched: int
    changed: int
    # Payments that would have been held or blocked, minus those that were.
    case_change: int
    # Only for payments.
    verdicts: RuleTestVerdicts | None
    changes: list[OutcomeChange]
    examples: list[RuleTestExample]


class RuleLimitsRequest(RuleReplay):
    """Compare other limits for one of the rule's conditions. The rest of the rule stays."""

    # The place of the condition in the rule, starting at 0.
    condition_index: Annotated[int, Field(ge=0)]
    # The rule's own limit is always added. Leave out to get limits around it.
    limits: Annotated[list[Value], Field(min_length=1, max_length=7)] | None = None

    @property
    def chosen(self) -> Condition:
        return self.condition.conditions[self.condition_index]

    @model_validator(mode="after")
    def limits_suit_the_condition(self) -> Self:
        if self.condition_index >= len(self.condition.conditions):
            raise ValueError("the rule has no such condition")
        if self.chosen.op not in HAS_LIMIT:
            raise ValueError(f"{self.chosen.field} is compared with one exact value, not a limit")
        if RULE_FIELDS[self.chosen.field].whole_numbers and not all(
            isinstance(limit, int) for limit in self.limits or []
        ):
            raise ValueError(f"{self.chosen.field} must be compared with whole numbers")
        return self


class LimitEffect(BaseModel):
    """What a limit would have changed for fraud, for genuine payments, or for unjudged ones."""

    # Went through at the time, but would have been held or blocked.
    stopped: PaymentTotal
    # Held or blocked at the time, or an extra check wasn't passed, but would have gone through.
    released: PaymentTotal
    # Payments that would have had an extra check, minus those that had one.
    check_change: int


class LimitResult(BaseModel):
    limit: Number
    matched: int
    changed: int
    # Payments that would have been held or blocked, minus those that were.
    case_change: int
    # Only for payments.
    fraud: LimitEffect | None
    genuine: LimitEffect | None
    waiting: LimitEffect | None


class RuleLimitsResponse(BaseModel):
    """What a rule would have done with each limit, compared with the decisions at the time."""

    checked: int
    skipped: int
    # How much fraud there was to find. With little of it, the differences say little.
    fraud_payments: int
    # From low to high.
    limits: list[LimitResult]


class RuleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    category: RuleCategory
    event_type: EventType
    condition: ConditionGroup
    outcome: Outcome
    enabled: bool
    version: int
    created_at: datetime
    updated_at: datetime


class RuleApproval(BaseModel):
    """What came of a change that another admin has to approve."""

    # Their email. Empty while nobody has looked at a change that counts already.
    by: str | None
    at: datetime | None
    # The change counted before anyone had approved it.
    applied_first: bool
    # In the 30 days before, one person gave the other their password, or both got theirs from the
    # same admin. So one person may have used both accounts.
    maybe_one_person: bool | None


class RuleVersionResponse(BaseModel):
    """A rule as it was from one change to the next."""

    version: int
    created_at: datetime
    # Their email. Empty for the rules that RiskShield started with.
    changed_by: str | None
    reason: str | None
    # Empty if the change needed no approval.
    approval: RuleApproval | None
    name: str
    category: RuleCategory
    event_type: EventType
    # As it was saved, such as {"all": [...]}.
    condition: dict[str, Any]
    outcome: Outcome
    enabled: bool
    # An earlier version that decided in the same way, if this one went back to it.
    same_as: int | None
    # How long this version has been deciding. Empty if it was off.
    on_seconds: int | None
    matched: int
    # Only for payments: how those that matched turned out.
    fraud: int | None
    genuine: int | None
    waiting: int | None


class RuleSnapshot(BaseModel):
    """A whole rule at one moment."""

    name: str
    category: RuleCategory
    event_type: EventType
    condition: dict[str, Any]
    outcome: Outcome
    enabled: bool


class RuleChangeResponse(BaseModel):
    """A change that another admin has to approve."""

    id: UUID
    rule_id: UUID
    status: RuleChangeStatus
    # Their emails.
    asked_by: str
    # You asked, so someone else has to approve it.
    mine: bool
    created_at: datetime
    # Only while it waits.
    waits_until: datetime | None
    reason: str
    before: RuleSnapshot
    after: RuleSnapshot
    # The version that the change made, if it counts.
    applied_version: int | None
    applied_first: bool
    decided_by: str | None
    closed_at: datetime | None
    # Why it was rejected.
    note: str | None
    # The person who asked, and whoever decided. Until then, an admin who can decide sees it for
    # themselves.
    maybe_one_person: bool | None


class RuleChangeRejection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Reason


class RuleFieldResponse(BaseModel):
    name: FieldName
    label: str
    unit: Unit
    event_types: list[EventType]


class RuleFieldsResponse(BaseModel):
    fields: list[RuleFieldResponse]
    operators: list[Operator]
    # Another admin has to approve changes that affect payments.
    approvals: bool
    # How many there are besides you.
    other_admins: int
