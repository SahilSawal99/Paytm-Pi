from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.enums import EventType, Outcome, RuleCategory
from app.rules.conditions import ConditionGroup, Operator
from app.rules.fields import RULE_FIELDS, FieldName, Unit
from app.schemas.common import PaymentTotal, TimeRange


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
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1F\x7F]*$"
        ),
    ]
    category: RuleCategory


class RuleCreate(RuleContent):
    enabled: bool = True


class RuleUpdate(RuleContent):
    # The version being edited. Refused if someone else has changed the rule since.
    version: Annotated[int, Field(ge=1)]


class RuleStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


class RuleTestRequest(RuleLogic):
    # The saved rule this would replace. Leave out for a new rule.
    rule_id: UUID | None = None
    range: TimeRange = TimeRange.WEEK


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


class RuleFieldResponse(BaseModel):
    name: FieldName
    label: str
    unit: Unit
    event_types: list[EventType]


class RuleFieldsResponse(BaseModel):
    fields: list[RuleFieldResponse]
    operators: list[Operator]
