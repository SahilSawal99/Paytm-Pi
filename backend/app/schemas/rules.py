from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.enums import EventType, Outcome, RuleCategory
from app.rules.conditions import ConditionGroup, Operator
from app.rules.fields import RULE_FIELDS, FieldName


class RuleContent(BaseModel):
    """What an admin can edit."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1F\x7F]*$"
        ),
    ]
    category: RuleCategory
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


class RuleCreate(RuleContent):
    enabled: bool = True


class RuleUpdate(RuleContent):
    # The version being edited. Refused if someone else has changed the rule since.
    version: Annotated[int, Field(ge=1)]


class RuleStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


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
    unit: Literal["paise", "hours", "count"]
    event_types: list[EventType]


class RuleFieldsResponse(BaseModel):
    fields: list[RuleFieldResponse]
    operators: list[Operator]
