import random
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Decision, Event, Rule, RuleVersion
from app.rules.conditions import ConditionGroup, Operator
from app.rules.fields import RULE_FIELDS, Facts, FieldName
from app.services import rule_testing
from app.services.rule_testing import matches_sql
from tests.conftest import API_KEY
from tests.test_dashboard_api import held_case, send

pytestmark = pytest.mark.usefixtures("seeded")

# Each test uses an amount of its own, so other tests' payments never match.
amounts = iter(range(1_000_001, 1_900_000, 1_001))


@pytest.fixture
def amount() -> int:
    return next(amounts)


@pytest.fixture
def customer() -> str:
    return f"cust_{uuid4()}"


def draft(amount: int, outcome: str = "hold", **changes: Any) -> dict[str, Any]:
    condition = {"field": "amount_paise", "op": "eq", "value": amount}
    return {
        "event_type": "payment",
        "condition": {"all": [condition]},
        "outcome": outcome,
        "range": "24h",
        **changes,
    }


async def run(client: AsyncClient, body: dict[str, Any]) -> dict[str, Any]:
    response = await client.post("/api/rules/test", json=body)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def test_new_rule_shows_what_would_change(
    client: AsyncClient, analyst: AsyncClient, customer: str, amount: int
) -> None:
    first = await send(client, customer, amount_paise=amount)
    second = await send(client, customer, amount_paise=amount)
    await send(client, customer, amount_paise=amount + 1)

    result = await run(analyst, draft(amount))
    assert result["checked"] >= 3
    assert (result["matched"], result["changed"], result["case_change"]) == (2, 2, 2)
    assert result["changes"] == [
        {"before": "allow", "after": "hold", "events": 2, "amount_paise": 2 * amount}
    ]
    assert [example["decision_id"] for example in result["examples"]] == [second, first]
    assert result["examples"][0]["customer_id"] == customer

    challenge = await run(analyst, draft(amount, "challenge"))
    assert (challenge["changed"], challenge["case_change"]) == (2, 0)


async def test_a_weaker_rule_changes_nothing_already_stopped(
    client: AsyncClient, analyst: AsyncClient, customer: str, amount: int
) -> None:
    amount += 2_000_000  # held already: a large amount from a new device
    await send(client, customer, amount_paise=amount)
    same = await run(analyst, draft(amount, "challenge"))
    assert (same["matched"], same["changed"], same["changes"]) == (1, 0, [])
    assert same["examples"][0]["before"] == same["examples"][0]["after"] == "hold"

    stronger = await run(analyst, draft(amount, "block"))
    assert stronger["changes"][0]["before"] == "hold"
    assert stronger["changes"][0]["after"] == "block"
    assert stronger["case_change"] == 0  # it already had a case


async def test_editing_a_live_rule_replaces_its_old_effect(
    client: AsyncClient, admin: AsyncClient, customer: str, amount: int
) -> None:
    saved = {
        "name": f"Test {uuid4()}",
        "category": "transaction_fraud",
        "event_type": "payment",
        "condition": draft(amount)["condition"],
        "outcome": "block",
    }
    rule = (await admin.post("/api/rules", json=saved)).json()
    try:
        await send(client, customer, amount_paise=amount)
    finally:
        await admin.patch(f"/api/rules/{rule['id']}/status", json={"enabled": False})

    unchanged = await run(admin, draft(amount, "block", rule_id=rule["id"]))
    assert (unchanged["matched"], unchanged["changed"]) == (1, 0)

    softer = await run(admin, draft(amount, "challenge", rule_id=rule["id"]))
    assert (softer["changes"][0]["before"], softer["changes"][0]["after"]) == (
        "block",
        "challenge",
    )
    assert softer["case_change"] == -1

    # Narrowed until it no longer matches: the payment would have gone through.
    released = await run(admin, draft(amount + 1, "block", rule_id=rule["id"]))
    assert released["matched"] == 0
    assert (released["changes"][0]["before"], released["changes"][0]["after"]) == (
        "block",
        "allow",
    )
    assert len(released["examples"]) == 1

    # As a separate new rule, the old one's block still stands.
    assert (await run(admin, draft(amount, "challenge")))["changed"] == 0


MATCHED = ("matched_fraud", "matched_genuine", "matched_waiting")


async def test_matching_payments_show_how_they_turned_out(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    held = {"all": [{"field": "amount_paise", "op": "eq", "value": 2_500_000}]}
    body = draft(0, condition=held, range="all")
    before = await run(analyst, body)
    for action in ("approve", "reject", "reject"):
        case_id = await held_case(client, analyst, customer)
        await analyst.post(f"/api/cases/{case_id}/{action}")
    await held_case(client, analyst, customer)
    after = await run(analyst, body)
    changes = {name: after["verdicts"][name] - before["verdicts"][name] for name in MATCHED}
    assert changes == {"matched_fraud": 2, "matched_genuine": 1, "matched_waiting": 1}
    # They were held already, so the rule stops nothing new.
    assert after["verdicts"]["fraud_stopped"] == before["verdicts"]["fraud_stopped"]


async def test_a_rule_shows_what_fraud_it_would_have_stopped(
    client: AsyncClient, analyst: AsyncClient, customer: str, amount: int
) -> None:
    """The reason for testing a rule: would it have caught what got through?"""
    fraud, corrected, _unreported = [
        await send(client, customer, amount_paise=amount) for _ in range(3)
    ]
    for decision_id, verdict in [(fraud, "fraud"), (corrected, "fraud"), (corrected, "genuine")]:
        reported = await client.post(
            "/v1/reports",
            json={"decision_id": decision_id, "verdict": verdict},
            headers={"X-API-Key": API_KEY},
        )
        assert reported.status_code == 200

    nothing = {"payments": 0, "amount_paise": 0}
    assert (await run(analyst, draft(amount)))["verdicts"] == {
        "matched_fraud": 1,
        "matched_genuine": 2,  # one of them because nobody reported it
        "matched_waiting": 0,
        "fraud_stopped": {"payments": 1, "amount_paise": amount},
        "genuine_stopped": {"payments": 2, "amount_paise": 2 * amount},
        "fraud_released": nothing,
    }
    # An extra check doesn't stop a payment.
    challenge = (await run(analyst, draft(amount, "challenge")))["verdicts"]
    assert challenge["matched_fraud"] == 1
    assert challenge["fraud_stopped"] == challenge["genuine_stopped"] == nothing


async def test_loosening_a_rule_shows_what_fraud_it_would_let_through(
    client: AsyncClient, admin: AsyncClient, customer: str, amount: int
) -> None:
    saved = draft(amount) | {"name": f"Test {uuid4()}", "category": "transaction_fraud"}
    del saved["range"]
    rule = (await admin.post("/api/rules", json=saved)).json()
    try:
        case_id = await held_case(client, admin, customer, amount)
    finally:
        await admin.patch(f"/api/rules/{rule['id']}/status", json={"enabled": False})
    await admin.post(f"/api/cases/{case_id}/reject")

    result = await run(admin, draft(amount + 1, rule_id=rule["id"]))
    assert result["verdicts"]["matched_fraud"] == 0
    assert result["verdicts"]["fraud_released"] == {"payments": 1, "amount_paise": amount}


async def test_only_the_chosen_type_and_period_are_checked(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str, amount: int
) -> None:
    decision_id = await send(client, customer, amount_paise=amount)
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(Decision)
            .where(Decision.id == decision_id)
            .values(created_at=func.now() - timedelta(days=3))
        )
    assert (await run(analyst, draft(amount, range="24h")))["matched"] == 0
    assert (await run(analyst, draft(amount, range="7d")))["matched"] == 1

    condition = {"all": [{"field": "payments_10m", "op": "gte", "value": 0}]}
    logins = await run(analyst, draft(0, event_type="login", condition=condition, range="all"))
    async with AsyncSession(app.state.engine) as session:
        total = await session.scalar(select(func.count(Event.id)).where(Event.type == "login"))
    assert logins["checked"] == logins["matched"] == total
    assert (logins["case_change"], logins["verdicts"]) == (0, None)


async def test_events_from_before_a_fact_existed_are_left_out(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str, amount: int
) -> None:
    old = await send(client, customer, amount_paise=amount)
    new = await send(client, customer, amount_paise=amount)
    of_amount = {"field": "amount_paise", "op": "eq", "value": amount}
    not_a_mule = {"field": "confirmed_mule", "op": "eq", "value": 0}
    body = draft(amount, condition={"all": [of_amount, not_a_mule]})
    before = await run(analyst, body)

    async with AsyncSession(app.state.engine) as session, session.begin():
        decision = await session.get_one(Decision, old)
        decision.facts = {k: v for k, v in decision.facts.items() if k != "confirmed_mule"}

    after = await run(analyst, body)
    assert (before["matched"], after["matched"]) == (2, 1)
    assert after["skipped"] - before["skipped"] == 1
    assert before["checked"] - after["checked"] == 1
    assert [example["decision_id"] for example in after["examples"]] == [new]
    # A rule that doesn't use the missing fact still counts the old event.
    assert (await run(analyst, draft(amount)))["matched"] == 2


async def test_testing_changes_nothing(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str, amount: int
) -> None:
    async def counts() -> list[int | None]:
        async with AsyncSession(app.state.engine) as session:
            return [
                await session.scalar(select(func.count(model.id)))
                for model in (Rule, RuleVersion, Decision)
            ]

    await send(client, customer, amount_paise=amount)
    before = await counts()
    await run(analyst, draft(amount, "block"))
    assert await counts() == before
    next_one = await send(client, customer, amount_paise=amount)
    assert (await analyst.get(f"/api/transactions/{next_one}")).json()["outcome"] == "allow"


def typed(decision: Decision) -> Facts:
    return {FieldName(name): value for name, value in decision.facts.items()}


async def test_sql_and_live_engine_agree(
    client: AsyncClient, session: AsyncSession, customer: str
) -> None:
    """The replay must give the live engine's answer for any rule and any facts."""
    rng = random.Random(1)  # noqa: S311
    sent = [await send(client, customer) for _ in range(50)]
    decisions = (await session.scalars(select(Decision).where(Decision.id.in_(sent)))).all()
    assert len(decisions) == 50
    for index, decision in enumerate(decisions):
        decision.facts = {
            "device_age_hours": rng.choice([0, 0.01, 0.1, 23.99, 24, 24.0, 5511.37]),
            "payments_10m": rng.randint(0, 4),
            "failed_logins_30m": rng.randint(0, 4),
            "accounts_on_device_24h": rng.randint(1, 5),
            "amount_paise": rng.choice([1, 2_000_000, 10**12, index]),
            "senders_24h": rng.randint(0, 4),
            "received_24h_paise": rng.choice([0, 2_500_000, 10**15]),
            "passed_on_percent_24h": rng.choice([0, 79.9, 80, 80.0, 100.1]),
            "payer_cleared": rng.randint(0, 1),
            "confirmed_mule": rng.randint(0, 1),
            "new_payee": rng.randint(0, 1),
            "sent_to_new_payees_24h_paise": rng.choice([0, 1_000_000, 10**15]),
            "times_largest_payment_90d": rng.choice([0, 1.9, 2, 2.0, 10**7]),
            "earlier_payments_90d": rng.randint(0, 6),
            "checks_not_passed_24h": rng.randint(0, 4),
            "fraud_device": rng.randint(0, 1),
            "others_with_fraud_on_device_30d": rng.randint(0, 3),
        }
    await session.flush()

    matches = 0
    for _ in range(150):
        conditions = []
        for name in rng.choices(list(RULE_FIELDS), k=rng.randint(1, 4)):
            facts = rng.choice(decisions).facts
            yes_no = RULE_FIELDS[name].unit == "yes_no"
            op = "eq" if yes_no else rng.choice(list(Operator))
            conditions.append({"field": name, "op": op, "value": facts[name]})
        group = ConditionGroup.model_validate({rng.choice(["all", "any"]): conditions})
        ids = [decision.id for decision in decisions]
        found = await session.scalars(
            select(Decision.id).where(Decision.id.in_(ids), matches_sql(group))
        )
        expected = {decision.id for decision in decisions if group.matching(typed(decision))}
        assert set(found) == expected, group
        matches += len(expected)
    assert matches > 500  # the comparison was not trivially empty


async def test_access_and_validation(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient
) -> None:
    assert (await client.post("/api/rules/test", json=draft(1))).status_code == 401
    missing = await analyst.post("/api/rules/test", json=draft(1, rule_id=str(uuid4())))
    assert missing.status_code == 404
    invalid: list[dict[str, Any]] = [
        {"outcome": "allow"},
        {"event_type": "login"},
        {"range": "1y"},
        {"condition": {"all": []}},
        {"name": "x"},
    ]
    for bad in invalid:
        response = await analyst.post("/api/rules/test", json=draft(1, **bad))
        assert response.status_code == 422, bad


async def test_a_slow_test_gives_up(analyst: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow(session: AsyncSession, rule: object) -> None:
        await session.execute(select(func.pg_sleep(2)))

    monkeypatch.setattr(rule_testing, "TIME_LIMIT_MS", 50)
    monkeypatch.setattr(rule_testing, "_replay", slow)
    response = await analyst.post("/api/rules/test", json=draft(1))
    assert response.status_code == 503
    assert "shorter time range" in response.json()["detail"]
