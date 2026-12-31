from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.money import format_rupees
from app.rules.conditions import ConditionGroup
from app.rules.engine import EnabledRule, evaluate
from app.rules.fields import Facts, FieldName

FACTS: Facts = {
    FieldName.AMOUNT_PAISE: 2_500_000,
    FieldName.DEVICE_AGE_HOURS: 0.5,
    FieldName.PAYMENTS_10M: 3,
    FieldName.FAILED_LOGINS_30M: 0,
    FieldName.ACCOUNTS_ON_DEVICE_24H: 1,
}


def condition(field: str = "payments_10m", op: str = "gte", value: object = 3) -> dict[str, Any]:
    return {"field": field, "op": op, "value": value}


def rule(outcome: str, name: str = "Rule", **group: Any) -> EnabledRule:
    content = {"name": name, "outcome": outcome, "condition": group or {"all": [condition()]}}
    return EnabledRule.model_validate({"id": str(uuid4()), "version": 1, **content})


@pytest.mark.parametrize(
    ("op", "below", "equal", "above"),
    [
        ("lt", False, False, True),
        ("lte", False, True, True),
        ("gt", True, False, False),
        ("gte", True, True, False),
        ("eq", False, True, False),
        ("ne", True, False, True),
    ],
)
def test_operators(op: str, below: bool, equal: bool, above: bool) -> None:
    """The fact is 3, compared with 2, 3 and 4."""
    for value, expected in [(2, below), (3, equal), (4, above)]:
        group = ConditionGroup.model_validate({"all": [condition(op=op, value=value)]})
        assert bool(group.matching(FACTS)) is expected


def test_all_needs_every_condition_and_any_needs_one() -> None:
    both = [condition(value=3), condition(value=99)]
    assert not ConditionGroup.model_validate({"all": both}).matching(FACTS)
    assert len(ConditionGroup.model_validate({"any": both}).matching(FACTS)) == 1


def test_no_matching_rule_means_allow() -> None:
    assert evaluate([rule("block", all=[condition(value=99)])], FACTS) == ("allow", [])


@pytest.mark.parametrize(
    ("outcomes", "winner"),
    [
        (["challenge", "block", "hold"], "block"),
        (["challenge", "hold"], "hold"),
        (["allow", "challenge"], "challenge"),
        (["allow"], "allow"),
    ],
)
def test_strongest_outcome_wins_and_every_reason_is_kept(outcomes: list[str], winner: str) -> None:
    verdict = evaluate([rule(outcome) for outcome in outcomes], FACTS)
    assert verdict.outcome == winner
    assert verdict.reasons[0]["outcome"] == winner
    assert len(verdict.reasons) == len(outcomes)


def test_reason_describes_only_what_matched() -> None:
    group = [
        condition("device_age_hours", "lt", 24),
        condition("amount_paise", "gte", 2_000_000),
        condition("amount_paise", "lt", 9_000_000),
    ]
    assert evaluate([rule("hold", all=group)], FACTS).reasons[0]["message"] == (
        "Device first used less than an hour ago, amount ₹25,000"
    )
    either = [condition(value=3), condition("failed_logins_30m", "gte", 5)]
    message = evaluate([rule("hold", any=either)], FACTS).reasons[0]["message"]
    assert message == "3 payments in 10 minutes"


@pytest.mark.parametrize(
    "group",
    [
        {},
        {"all": []},
        {"all": [condition()], "any": [condition()]},
        {"all": [condition()] * 11},
        {"all": [condition()], "code": "import os"},
        {"all": [condition("__class__")]},
        {"all": [condition(op="eval")]},
        {"all": [condition(value="3")]},
        {"all": [condition(value=True)]},
        {"all": [condition(value=-1)]},
        {"all": [condition(value=2.5)]},
        {"all": [condition("device_age_hours", value=float("nan"))]},
        {"all": [condition("confirmed_mule", "gte", 1)]},
        {"all": [condition("confirmed_mule", "eq", 2)]},
        {"all": [condition("confirmed_mule", "eq", 0.5)]},
        {"all": [condition("new_payee", "gte", 1)]},
        {"all": [condition("earlier_payments_90d", "gte", 5.5)]},
        {"all": [{"all": [condition()]}]},
    ],
)
def test_invalid_conditions_are_rejected(group: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ConditionGroup.model_validate(group)


@pytest.mark.parametrize(
    ("paise", "text"),
    [
        (5, "₹0.05"),
        (100, "₹1"),
        (99_900, "₹999"),
        (100_000, "₹1,000"),
        (12_345_650, "₹1,23,456.50"),
        (10**12, "₹10,00,00,00,000"),
    ],
)
def test_format_rupees(paise: int, text: str) -> None:
    assert format_rupees(paise) == text
