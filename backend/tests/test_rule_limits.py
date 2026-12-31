"""Comparing other limits for one of a rule's conditions."""

import random
from collections import Counter
from collections.abc import Iterator
from datetime import timedelta
from itertools import count
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Decision, Event, ExtraCheck, PaymentReview, Rule
from app.models.enums import Outcome
from app.rules.conditions import HAS_LIMIT, Condition, Operator
from app.rules.engine import STRENGTH
from app.rules.fields import RULE_FIELDS, FieldName, Number
from app.schemas.rules import LimitEffect, RuleLimitsRequest, RuleTestRequest
from app.services import rule_limits, rule_testing
from app.services.rule_limits import compare_limits, suggested_limits
from app.services.rule_testing import run_rule_test
from tests.conftest import API_KEY
from tests.test_dashboard_api import send
from tests.test_payment_reviews import report

pytestmark = pytest.mark.usefixtures("seeded")

# Every test gets amounts of its own, too small for any of the starter rules.
_starts = count(300_000, 1_000)


@pytest.fixture
def start() -> int:
    return next(_starts)


@pytest.fixture
def customer() -> str:
    return f"cust_{uuid4()}"


def draft(start: int, limit: int, outcome: str = "hold", **changes: Any) -> dict[str, Any]:
    """At least this amount. The second condition keeps the payments of other tests out."""
    conditions = [
        {"field": "amount_paise", "op": "lt", "value": start + 1_000},
        {"field": "amount_paise", "op": "gte", "value": limit},
    ]
    return {
        "event_type": "payment",
        "condition": {"all": conditions},
        "outcome": outcome,
        "range": "24h",
        "condition_index": 1,
        **changes,
    }


async def compare(client: AsyncClient, body: dict[str, Any]) -> dict[str, Any]:
    response = await client.post("/api/rules/limits", json=body)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def saved(admin: AsyncClient, body: dict[str, Any]) -> str:
    rule = {key: body[key] for key in ("event_type", "condition", "outcome")}
    response = await admin.post(
        "/api/rules", json=rule | {"name": f"Test {uuid4()}", "category": "transaction_fraud"}
    )
    assert response.status_code == 201, response.text
    rule_id: str = response.json()["id"]
    return rule_id


def total(*amounts: int) -> dict[str, int]:
    return {"payments": len(amounts), "amount_paise": sum(amounts)}


def effect(
    stopped: tuple[int, ...] = (), released: tuple[int, ...] = (), check_change: int = 0
) -> dict[str, Any]:
    return {
        "stopped": total(*stopped),
        "released": total(*released),
        "check_change": check_change,
    }


async def test_a_lower_limit_shows_what_it_would_have_stopped(
    client: AsyncClient, analyst: AsyncClient, customer: str, start: int
) -> None:
    small, middle, large = start + 100, start + 200, start + 300
    await report(client, await send(client, customer, amount_paise=small), "genuine")
    await send(client, customer, amount_paise=middle)  # nobody reported it, so it was genuine
    await report(client, await send(client, customer, amount_paise=large), "fraud")

    result = await compare(analyst, draft(start, large + 1, limits=[large, small]))
    assert result["checked"] >= 3
    assert result["fraud_payments"] >= 1
    assert result["limits"] == [
        {
            "limit": small,
            "matched": 3,
            "changed": 3,
            "case_change": 3,
            "fraud": effect(stopped=(large,)),
            "genuine": effect(stopped=(small, middle)),
            "waiting": effect(),
        },
        {
            "limit": large,
            "matched": 1,
            "changed": 1,
            "case_change": 1,
            "fraud": effect(stopped=(large,)),
            "genuine": effect(),
            "waiting": effect(),
        },
        # The rule's own limit, for comparison.
        {
            "limit": large + 1,
            "matched": 0,
            "changed": 0,
            "case_change": 0,
            "fraud": effect(),
            "genuine": effect(),
            "waiting": effect(),
        },
    ]


async def test_a_higher_limit_shows_what_it_would_have_let_through(
    client: AsyncClient, admin: AsyncClient, start: int
) -> None:
    amounts = {"fraud": start + 100, "genuine": start + 200, None: start + 300}
    body = draft(start, start, limits=[start + 200, start + 999])
    rule_id = await saved(admin, body)
    try:
        for verdict, amount in amounts.items():
            decision_id = await send(client, f"cust_{uuid4()}", amount_paise=amount)
            if verdict:
                await report(client, decision_id, verdict)
    finally:
        await admin.patch(f"/api/rules/{rule_id}/status", json={"enabled": False})

    own, higher, highest = (await compare(admin, body | {"rule_id": rule_id}))["limits"]
    assert (own["matched"], own["changed"], own["case_change"]) == (3, 0, 0)
    assert own["fraud"] == own["genuine"] == own["waiting"] == effect()

    assert (higher["matched"], higher["changed"], higher["case_change"]) == (2, 1, -1)
    assert higher["fraud"] == effect(released=(start + 100,))
    assert higher["genuine"] == higher["waiting"] == effect()

    assert (highest["matched"], highest["changed"], highest["case_change"]) == (0, 3, -3)
    assert highest["fraud"] == effect(released=(start + 100,))
    assert highest["genuine"] == effect(released=(start + 200,))
    assert highest["waiting"] == effect(released=(start + 300,))

    # As a separate new rule, the saved one still stands.
    apart = (await compare(admin, body))["limits"]
    assert [limit["changed"] for limit in apart] == [0, 0, 0]


async def test_a_rule_that_asks_for_a_check_shows_how_many_more_there_would_be(
    client: AsyncClient, admin: AsyncClient, start: int
) -> None:
    body = draft(start, start + 500, "challenge", limits=[start, start + 900])
    rule_id = await saved(admin, body)
    try:
        for amount, verdict in ((100, "fraud"), (200, "genuine"), (300, "genuine")):
            decision_id = await send(client, f"cust_{uuid4()}", amount_paise=start + amount)
            await report(client, decision_id, verdict)
        # These had a check. The first one wasn't passed, so that payment was stopped.
        failed = await send(client, f"cust_{uuid4()}", amount_paise=start + 600)
        passed = await send(client, f"cust_{uuid4()}", amount_paise=start + 700)
    finally:
        await admin.patch(f"/api/rules/{rule_id}/status", json={"enabled": False})
    for decision_id, result in ((failed, "failed"), (passed, "passed")):
        response = await client.post(
            "/v1/check-results",
            json={"decision_id": decision_id, "result": result},
            headers={"X-API-Key": API_KEY},
        )
        assert response.status_code == 200, response.text
    await report(client, failed, "fraud")

    lower, own, higher = (await compare(admin, body | {"rule_id": rule_id}))["limits"]
    # Nobody knows how these checks would have ended, so none of the payments counts as stopped.
    assert lower["fraud"] == effect(check_change=1)
    assert lower["genuine"] == effect(check_change=2)
    assert own["fraud"] == own["genuine"] == effect()
    # Without the check, the one that wasn't passed would have gone through.
    assert higher["fraud"] == effect(released=(start + 600,), check_change=-1)
    assert higher["genuine"] == effect(check_change=-1)
    assert [limit["case_change"] for limit in (lower, own, higher)] == [0, 0, 0]


async def test_the_rules_own_limit_is_always_there(analyst: AsyncClient, start: int) -> None:
    async def limits(**changes: Any) -> list[Number]:
        result = await compare(analyst, draft(start, 2_000_000, **changes))
        return [limit["limit"] for limit in result["limits"]]

    assert await limits(limits=[3_000_000, 1_000_000, 3_000_000]) == [
        1_000_000,
        2_000_000,
        3_000_000,
    ]
    assert await limits(limits=[2_000_000]) == [2_000_000]
    # Without any, there are some around it.
    suggested = [500_000, 1_000_000, 1_500_000, 2_000_000, 2_500_000, 3_000_000, 4_000_000]
    assert await limits() == suggested
    assert await limits(limits=None) == suggested


async def test_logins_only_show_how_many_would_match(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    for _ in range(3):
        await send(client, customer, "login", success=False)
    failed_logins = {"field": "failed_logins_30m", "op": "gte", "value": 2}
    result = await compare(
        analyst,
        draft(0, 0, event_type="login", condition={"all": [failed_logins]}, condition_index=0),
    )
    limits = {limit["limit"]: limit for limit in result["limits"]}
    assert list(limits) == [1, 2, 3, 4, 5, 6, 7]
    assert limits[1]["matched"] > limits[3]["matched"] >= 1
    for limit in limits.values():
        assert (limit["fraud"], limit["genuine"], limit["waiting"]) == (None, None, None)
        assert (limit["changed"], limit["case_change"]) == (limit["matched"], 0)


SUGGESTED: list[tuple[FieldName, Operator, Number, list[Number]]] = [
    # Paise. Three digits are enough: nobody wants a limit of ₹18,750.
    (FieldName.AMOUNT_PAISE, Operator.GTE, 2_500_000,
     [625_000, 1_250_000, 1_880_000, 2_500_000, 3_120_000, 3_750_000, 5_000_000]),
    # The rule's own limit is never rounded.
    (FieldName.AMOUNT_PAISE, Operator.GTE, 1_234_567,
     [309_000, 617_000, 926_000, 1_234_567, 1_540_000, 1_850_000, 2_470_000]),
    (FieldName.AMOUNT_PAISE, Operator.GTE, 10**15,
     [25 * 10**13, 5 * 10**14, 75 * 10**13, 10**15]),
    (FieldName.DEVICE_AGE_HOURS, Operator.LT, 24, [6, 12, 18, 24, 30, 36, 48]),
    (FieldName.TIMES_LARGEST_PAYMENT_90D, Operator.GTE, 2, [0.5, 1, 1.5, 2, 2.5, 3, 4]),
    (FieldName.PASSED_ON_PERCENT_24H, Operator.GTE, 80, [20, 40, 60, 80, 100]),
    (FieldName.PASSED_ON_PERCENT_24H, Operator.GTE, 120, [30, 60, 90, 120, 150, 180, 240]),
    # Small counts get their neighbours.
    (FieldName.FAILED_LOGINS_30M, Operator.GTE, 5, [2, 3, 4, 5, 6, 7, 8]),
    (FieldName.CHECKS_NOT_PASSED_24H, Operator.GTE, 1, [1, 2, 3, 4, 5, 6, 7]),
    # "More than 0" says something. "At least 0" and "less than 0" don't.
    (FieldName.CHECKS_NOT_PASSED_24H, Operator.GT, 1, [0, 1, 2, 3, 4, 5, 6]),
    (FieldName.CHECKS_NOT_PASSED_24H, Operator.LTE, 0, [0, 1, 2, 3, 4, 5, 6]),
    (FieldName.CHECKS_NOT_PASSED_24H, Operator.LT, 1, [1, 2, 3, 4, 5, 6, 7]),
    (FieldName.CHECKS_NOT_PASSED_24H, Operator.GTE, 0, [0, 1, 2, 3, 4, 5, 6]),
    (FieldName.PAYMENTS_10M, Operator.GT, 10, [2, 5, 8, 10, 12, 15, 20]),
    # There is nothing around 0 to suggest, so staff have to say what they want to compare.
    (FieldName.AMOUNT_PAISE, Operator.GT, 0, [0]),
]  # fmt: skip


@pytest.mark.parametrize(("field", "op", "value", "expected"), SUGGESTED)
def test_suggested_limits(
    field: FieldName, op: Operator, value: Number, expected: list[Number]
) -> None:
    condition = Condition(field=field, op=op, value=value)
    limits = suggested_limits(condition)
    assert limits == expected
    for limit in limits:  # each could be saved in the rule
        Condition(field=field, op=op, value=limit)


async def test_events_from_before_a_fact_existed_are_left_out(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str, start: int
) -> None:
    old = await send(client, customer, amount_paise=start)
    await send(client, customer, amount_paise=start)
    body = draft(start, start + 1, limits=[start])
    body["condition"]["all"].append({"field": "confirmed_mule", "op": "eq", "value": 0})
    before = await compare(analyst, body)
    async with AsyncSession(app.state.engine) as session, session.begin():
        decision = await session.get_one(Decision, old)
        decision.facts = {k: v for k, v in decision.facts.items() if k != "confirmed_mule"}
    after = await compare(analyst, body)
    assert (before["limits"][0]["matched"], after["limits"][0]["matched"]) == (2, 1)
    assert after["skipped"] - before["skipped"] == 1
    assert before["checked"] - after["checked"] == 1


RULE, OTHER_RULE = uuid4(), uuid4()


def random_history(rng: random.Random, decisions: list[Decision]) -> Iterator[Any]:
    """Every way in which a payment can have been decided and turned out."""
    for number, decision in enumerate(decisions):
        decision.facts = {
            "amount_paise": rng.choice([1, 2_000_000, 2_500_000, 10**12, number]),
            "device_age_hours": rng.choice([0, 0.01, 23.99, 24, 24.0, 36, 5511.37]),
            "payments_10m": rng.randint(0, 4),
            "passed_on_percent_24h": rng.choice([0, 79.9, 80, 80.0, 100.1]),
            "times_largest_payment_90d": rng.choice([0, 1.9, 2, 2.0, 10**7]),
            "new_payee": rng.randint(0, 1),
        }
        reasons = [
            {"rule_id": str(rule), "outcome": rng.choice(["challenge", "hold", "block"])}
            for rule in (RULE, OTHER_RULE)
            if rng.random() < 0.5
        ]
        decision.reasons = reasons
        decision.outcome = max(
            (reason["outcome"] for reason in reasons),
            key=lambda name: STRENGTH[Outcome(name)],
            default="allow",
        )
        if decision.outcome == "challenge" and rng.random() < 0.8:
            result = rng.choice(["passed", "failed", "no_answer"])
            yield ExtraCheck(
                decision_id=decision.id,
                customer_id=select(Event.customer_id)
                .where(Event.id == decision.event_id)
                .scalar_subquery(),
                result=result,
                # Passed, but the customer had stopped their payments by then.
                went_ahead=result == "passed" and rng.random() < 0.7,
            )
        if rng.random() < 0.6:
            yield PaymentReview(
                decision_id=decision.id,
                device_id=select(Event.device_id)
                .where(Event.id == decision.event_id)
                .scalar_subquery(),
                verdict=rng.choice(["fraud", "genuine"]),
                source="client",
            )


async def test_every_figure_is_right_for_any_rule(
    client: AsyncClient, session: AsyncSession, customer: str
) -> None:
    """Worked out again in Python, event by event, and compared with testing the rule with each
    limit in its place."""
    rng = random.Random(1)  # noqa: S311
    sent = [UUID(await send(client, customer)) for _ in range(80)]
    decisions = list(await session.scalars(select(Decision).where(Decision.id.in_(sent))))
    assert len(decisions) == 80
    added = list(random_history(rng, decisions))
    session.add_all(added)
    await session.flush()
    # Only here, and undone afterwards: the rest is too old to be checked.
    await session.execute(
        update(Decision)
        .where(Decision.id.not_in(sent))
        .values(created_at=func.now() - timedelta(days=2))
    )
    checks = {row.decision_id: row for row in added if isinstance(row, ExtraCheck)}
    verdicts = {row.decision_id: row.verdict for row in added if isinstance(row, PaymentReview)}
    events = await session.execute(select(Event.id, Event.amount_paise))
    paise = {row.id: row.amount_paise for row in events}

    def expected(rule: RuleTestRequest) -> tuple[Counter[str], dict[str, dict[str, Any]]]:
        figures: Counter[str] = Counter()
        effects: dict[str, dict[str, Any]] = {
            truth: {"stopped": [], "released": [], "check_change": 0}
            for truth in ("fraud", "genuine", "waiting")
        }
        for decision in decisions:
            check = checks.get(decision.id)
            if check and check.result == "passed" and not check.went_ahead:
                continue
            not_passed = check is not None and check.result != "passed"

            def stops(strength: int, not_passed: bool = not_passed) -> bool:
                return strength >= 2 or (strength == 1 and not_passed)

            before = STRENGTH[Outcome(decision.outcome)]
            after = before
            if rule.rule_id:
                other = [r for r in decision.reasons if r["rule_id"] != str(rule.rule_id)]
                after = max((STRENGTH[r["outcome"]] for r in other), default=0)
            matched = bool(
                rule.condition.matching({FieldName(k): v for k, v in decision.facts.items()})
            )
            if matched:
                after = max(after, STRENGTH[rule.outcome])
            truth = verdicts.get(decision.id) or ("waiting" if stops(before) else "genuine")

            figures["checked"] += 1
            figures["fraud"] += truth == "fraud"
            figures["matched"] += matched
            figures["changed"] += before != after
            figures["case_change"] += (after >= 2) - (before >= 2)
            effects[truth]["check_change"] += (after == 1) - (before == 1)
            if stops(before) != stops(after):
                name = "stopped" if stops(after) else "released"
                effects[truth][name].append(paise[decision.event_id])
        return figures, effects

    seen: Counter[str] = Counter()
    for _ in range(120):
        conditions: list[dict[str, Any]] = []
        for name in rng.choices(list(decisions[0].facts), k=rng.randint(1, 4)):
            yes_no = RULE_FIELDS[FieldName(name)].unit == "yes_no"
            value = rng.choice(decisions).facts[name]
            conditions.append(
                {
                    "field": name,
                    "op": "eq" if yes_no else rng.choice(list(Operator)),
                    "value": value,
                }
            )
        with_limit = [i for i, c in enumerate(conditions) if c["op"] in HAS_LIMIT]
        if not with_limit:
            continue
        index = rng.choice(with_limit)
        kind = rng.choice(["all", "any"])
        body = {
            "event_type": "payment",
            "condition": {kind: conditions},
            "outcome": rng.choice(["challenge", "hold", "block"]),
            "range": "24h",
            "rule_id": rng.choice([None, RULE]),
        }
        field = conditions[index]["field"]
        limits = [rng.choice(decisions).facts[field] for _ in range(4)]
        result = await compare_limits(
            session,
            RuleLimitsRequest.model_validate(
                body | {"condition_index": index, "limits": rng.choice([None, limits])}
            ),
        )
        shown = [row.limit for row in result.limits]
        assert conditions[index]["value"] in shown
        assert shown == sorted(set(shown))
        for row in result.limits:
            changed = [
                c | {"value": row.limit} if i == index else c for i, c in enumerate(conditions)
            ]
            rule = RuleTestRequest.model_validate(body | {"condition": {kind: changed}})
            figures, effects = expected(rule)
            assert (result.checked, result.skipped) == (figures["checked"], 0)
            assert result.fraud_payments == figures["fraud"]
            assert (row.matched, row.changed, row.case_change) == (
                figures["matched"],
                figures["changed"],
                figures["case_change"],
            ), rule
            for truth, wanted in effects.items():
                found: LimitEffect = getattr(row, truth)
                assert found.model_dump() == effect(**wanted), (truth, rule)
                seen[f"{truth} stopped"] += len(wanted["stopped"])
                seen[f"{truth} released"] += len(wanted["released"])
                seen[f"{truth} checks"] += abs(wanted["check_change"])

            tested = await run_rule_test(session, rule)
            assert tested.verdicts is not None
            assert (tested.matched, tested.changed, tested.case_change) == (
                row.matched,
                row.changed,
                row.case_change,
            )
            assert row.fraud is not None and row.genuine is not None
            assert tested.verdicts.fraud_stopped == row.fraud.stopped
            assert tested.verdicts.fraud_released == row.fraud.released
            assert tested.verdicts.genuine_stopped == row.genuine.stopped
    # A payment that waits for a verdict was stopped already, so a rule can only release it.
    assert seen.pop("waiting stopped") == 0
    assert min(seen.values()) > 100, seen  # the comparison was not trivially empty


async def test_access_and_validation(client: AsyncClient, analyst: AsyncClient, start: int) -> None:
    body = draft(start, start)
    assert (await client.post("/api/rules/limits", json=body)).status_code == 401
    assert (
        await client.post("/api/rules/limits", json=body, headers={"X-API-Key": API_KEY})
    ).status_code == 401
    missing = await analyst.post("/api/rules/limits", json=body | {"rule_id": str(uuid4())})
    assert missing.status_code == 404

    exact = {"field": "amount_paise", "op": "eq", "value": 1}
    different = {"field": "amount_paise", "op": "ne", "value": 1}
    yes_no = {"field": "new_payee", "op": "eq", "value": 1}
    invalid: list[dict[str, Any]] = [
        {"condition_index": 2},
        {"condition_index": -1},
        {"condition_index": None},
        {"condition": {"all": [exact]}, "condition_index": 0},
        {"condition": {"all": [different]}, "condition_index": 0},
        {"condition": {"any": [yes_no]}, "condition_index": 0},
        {"limits": []},
        {"limits": list(range(8))},
        {"limits": [1.5]},  # half a paisa
        {"limits": [-1]},
        {"limits": [10**15 + 1]},
        {"limits": ["1"]},
        {"limits": [True]},
        {"outcome": "allow"},
        {"event_type": "login"},
        {"name": "x"},
    ]
    for bad in invalid:
        response = await analyst.post("/api/rules/limits", json=body | bad)
        assert response.status_code == 422, bad
    nan = '{"limits": [NaN], ' + '"condition_index": 0}'
    response = await analyst.post(
        "/api/rules/limits", content=nan, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422


async def test_comparing_changes_nothing(app: FastAPI, admin: AsyncClient, start: int) -> None:
    body = draft(start, start)
    rule_id = await saved(admin, body)
    async with AsyncSession(app.state.engine) as session:
        before = await session.get_one(Rule, UUID(rule_id))
    await compare(admin, body | {"rule_id": rule_id})
    async with AsyncSession(app.state.engine) as session:
        after = await session.get_one(Rule, UUID(rule_id))
    await admin.patch(f"/api/rules/{rule_id}/status", json={"enabled": False})
    assert (after.condition, after.version, after.updated_at) == (
        before.condition,
        before.version,
        before.updated_at,
    )


async def test_a_slow_comparison_gives_up(
    analyst: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def slow(session: AsyncSession, rule: object) -> None:
        await session.execute(select(func.pg_sleep(2)))

    monkeypatch.setattr(rule_testing, "TIME_LIMIT_MS", 50)
    monkeypatch.setattr(rule_limits, "_compare", slow)
    response = await analyst.post("/api/rules/limits", json=draft(1, 1))
    assert response.status_code == 503
    assert "shorter time range" in response.json()["detail"]
