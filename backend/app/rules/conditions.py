"""Rule conditions, stored as JSON and evaluated here. Nothing is ever run as code.

{"all": [{"field": "amount_paise", "op": "gte", "value": 5000000}]}
"""

import operator
from collections.abc import Callable
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, model_validator

from app.rules.fields import RULE_FIELDS, Facts, FieldName, Number

MAX_CONDITIONS = 10
MAX_VALUE = 10**15


class Operator(StrEnum):
    LT = "lt"
    LTE = "lte"
    GT = "gt"
    GTE = "gte"
    EQ = "eq"
    NE = "ne"


# The others match one exact value, so there is no limit to raise or lower.
HAS_LIMIT = (Operator.LT, Operator.LTE, Operator.GT, Operator.GTE)

Value = Annotated[StrictInt | StrictFloat, Field(ge=0, le=MAX_VALUE, allow_inf_nan=False)]

_COMPARE: dict[Operator, Callable[[Number, Number], bool]] = {
    Operator.LT: operator.lt,
    Operator.LTE: operator.le,
    Operator.GT: operator.gt,
    Operator.GTE: operator.ge,
    Operator.EQ: operator.eq,
    Operator.NE: operator.ne,
}


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: FieldName
    op: Operator
    value: Value

    @model_validator(mode="after")
    def value_suits_the_field(self) -> Self:
        field = RULE_FIELDS[self.field]
        if field.whole_numbers and not isinstance(self.value, int):
            raise ValueError(f"{self.field} must be compared with a whole number")
        if field.unit == "yes_no" and (self.op != Operator.EQ or self.value not in (0, 1)):
            raise ValueError(f"{self.field} can only be equal to 1 (yes) or 0 (no)")
        return self

    def matches(self, facts: Facts) -> bool:
        return _COMPARE[self.op](facts[self.field], self.value)


Conditions = Annotated[list[Condition], Field(min_length=1, max_length=MAX_CONDITIONS)]


class ConditionGroup(BaseModel):
    """Either every condition must match ("all") or at least one ("any")."""

    model_config = ConfigDict(extra="forbid")

    all: Conditions | None = None
    any: Conditions | None = None

    @model_validator(mode="after")
    def exactly_one_kind(self) -> Self:
        if (self.all is None) == (self.any is None):
            raise ValueError('use exactly one of "all" or "any"')
        return self

    @property
    def conditions(self) -> list[Condition]:
        return self.all or self.any or []

    def matching(self, facts: Facts) -> list[Condition]:
        """The conditions that made the group match, or an empty list if it does not."""
        matched = [condition for condition in self.conditions if condition.matches(facts)]
        if self.all is not None and len(matched) < len(self.all):
            return []
        return matched
