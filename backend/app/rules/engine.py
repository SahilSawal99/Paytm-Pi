from collections.abc import Iterable
from functools import lru_cache
from typing import Any, NamedTuple

from pydantic import BaseModel, TypeAdapter
from sqlalchemy import Select, String, cast, func, select
from sqlalchemy.dialects.postgresql import aggregate_order_by

from app.models import Rule
from app.models.enums import Outcome
from app.rules.conditions import ConditionGroup
from app.rules.fields import RULE_FIELDS, Facts

# Weakest first, so a higher number wins.
STRENGTH = {
    Outcome.ALLOW: 0,
    Outcome.CHALLENGE: 1,
    Outcome.HOLD: 2,
    Outcome.BLOCK: 3,
}


class EnabledRule(BaseModel):
    id: str
    version: int
    name: str
    outcome: Outcome
    condition: ConditionGroup


_RULES = TypeAdapter(tuple[EnabledRule, ...])


def enabled_rules(event_type: Any) -> Select[str]:
    """All rules that are on for this type of event, as one piece of JSON text for read_rules.

    One piece, so it can be a part of another query. It is asked for every event, so a change to a
    rule counts from the next one.
    """
    rule = func.json_build_object(
        *(part for name in EnabledRule.model_fields for part in (name, getattr(Rule, name)))
    )
    rules = func.json_agg(aggregate_order_by(rule, Rule.name))
    return select(func.coalesce(cast(rules, String), "[]")).where(
        Rule.enabled, Rule.event_type == event_type
    )


@lru_cache(maxsize=32)
def read_rules(text: str) -> tuple[EnabledRule, ...]:
    """Remembers the latest ones, because checking the same rules again for every event takes
    noticeable time. A rule that changed has another text, so an old one is never used for it.
    """
    return _RULES.validate_json(text)


class Verdict(NamedTuple):
    outcome: Outcome
    reasons: list[dict[str, Any]]


# The answer to every payment by a customer who stopped their payments. It isn't a rule, so nobody
# can edit it or turn it off by accident, and its reason has no rule_id.
PAYMENTS_STOPPED = Verdict(
    Outcome.BLOCK,
    [
        {
            "rule_id": None,
            "rule_version": None,
            "rule": "Payments stopped by the customer",
            "outcome": Outcome.BLOCK,
            "message": "All payments are blocked until staff allow them again",
        }
    ],
)


def evaluate(rules: Iterable[EnabledRule], facts: Facts) -> Verdict:
    """The strongest outcome of all matching rules, or allow if none match."""
    reasons: list[dict[str, Any]] = []
    for rule in rules:
        matched = rule.condition.matching(facts)
        if matched:
            # Two conditions can test the same fact, such as a range. Mention it once.
            fields = dict.fromkeys(condition.field for condition in matched)
            message = ", ".join(RULE_FIELDS[field].describe(facts[field]) for field in fields)
            reasons.append(
                {
                    "rule_id": rule.id,
                    "rule_version": rule.version,
                    "rule": rule.name,
                    "outcome": rule.outcome,
                    "message": message[0].upper() + message[1:],
                }
            )
    reasons.sort(key=lambda reason: STRENGTH[Outcome(reason["outcome"])], reverse=True)
    return Verdict(Outcome(reasons[0]["outcome"]) if reasons else Outcome.ALLOW, reasons)
