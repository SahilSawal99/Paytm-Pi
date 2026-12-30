from collections.abc import Iterable
from typing import Any, NamedTuple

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


def evaluate(rules: Iterable[Rule], facts: Facts) -> Verdict:
    """The strongest outcome of all matching rules, or allow if none match."""
    reasons: list[dict[str, Any]] = []
    for rule in rules:
        matched = ConditionGroup.model_validate(rule.condition).matching(facts)
        if matched:
            # Two conditions can test the same fact, such as a range. Mention it once.
            fields = dict.fromkeys(condition.field for condition in matched)
            message = ", ".join(RULE_FIELDS[field].describe(facts[field]) for field in fields)
            reasons.append(
                {
                    "rule_id": str(rule.id),
                    "rule_version": rule.version,
                    "rule": rule.name,
                    "outcome": rule.outcome,
                    "message": message[0].upper() + message[1:],
                }
            )
    reasons.sort(key=lambda reason: STRENGTH[Outcome(reason["outcome"])], reverse=True)
    return Verdict(Outcome(reasons[0]["outcome"]) if reasons else Outcome.ALLOW, reasons)
