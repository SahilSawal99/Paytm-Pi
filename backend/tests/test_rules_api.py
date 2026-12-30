from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, Rule, RuleVersion
from app.seed import SEED_RULES, seed_rules

pytestmark = pytest.mark.usefixtures("seeded")


def new_rule(**changes: Any) -> dict[str, Any]:
    """A valid rule that no test event will ever match."""
    return {
        "name": f"Test {uuid4()}",
        "category": "transaction_fraud",
        "event_type": "payment",
        "condition": {"all": [{"field": "amount_paise", "op": "gt", "value": 10**14}]},
        "outcome": "hold",
        **changes,
    }


async def test_everyone_signed_in_can_read(analyst: AsyncClient) -> None:
    rules = (await analyst.get("/api/rules")).json()
    assert {rule.name for rule in SEED_RULES} <= {rule["name"] for rule in rules}
    assert (await analyst.get(f"/api/rules/{rules[0]['id']}")).json() == rules[0]

    fields = (await analyst.get("/api/rule-fields")).json()
    assert fields["fields"][0] == {
        "name": "amount_paise",
        "label": "Payment amount",
        "unit": "paise",
        "event_types": ["payment"],
    }
    assert fields["operators"] == ["lt", "lte", "gt", "gte", "eq", "ne"]


async def test_only_admins_can_write(
    client: AsyncClient, analyst: AsyncClient, admin: AsyncClient
) -> None:
    rule = (await admin.post("/api/rules", json=new_rule())).json()
    path = f"/api/rules/{rule['id']}"
    for who, status in [(client, 401), (analyst, 403)]:
        assert (await who.post("/api/rules", json=new_rule())).status_code == status
        assert (await who.put(path, json=new_rule(version=1))).status_code == status
        assert (await who.patch(f"{path}/status", json={"enabled": False})).status_code == status
    assert (await client.get("/api/rules")).status_code == 401
    assert (await admin.get(path)).json() == rule


async def test_changes_are_versioned_and_audited(app: FastAPI, admin: AsyncClient) -> None:
    created = await admin.post("/api/rules", json=new_rule())
    assert created.status_code == 201
    rule = created.json()
    assert (rule["version"], rule["enabled"]) == (1, True)
    path = f"/api/rules/{rule['id']}"

    edit = new_rule(name=rule["name"], outcome="block", version=1)
    updated = (await admin.put(path, json=edit)).json()
    assert (updated["version"], updated["outcome"]) == (2, "block")
    assert updated["updated_at"] > rule["updated_at"]

    disabled = (await admin.patch(f"{path}/status", json={"enabled": False})).json()
    assert (disabled["version"], disabled["enabled"]) == (3, False)

    # Saving without a change adds nothing.
    await admin.put(path, json=edit | {"version": 3})
    await admin.patch(f"{path}/status", json={"enabled": False})

    async with AsyncSession(app.state.engine) as session:
        versions = (
            await session.scalars(
                select(RuleVersion)
                .where(RuleVersion.rule_id == rule["id"])
                .order_by(RuleVersion.version)
            )
        ).all()
        entries = (
            await session.scalars(
                select(AuditLog)
                .where(AuditLog.target_id == rule["id"])
                .order_by(AuditLog.created_at)
            )
        ).all()
    assert [(v.snapshot["outcome"], v.snapshot["enabled"]) for v in versions] == [
        ("hold", True),
        ("block", True),
        ("block", False),
    ]
    assert [entry.action for entry in entries] == ["rule.created", "rule.updated", "rule.disabled"]
    assert entries[1].details["before"]["outcome"] == "hold"
    assert entries[1].details["after"]["outcome"] == "block"
    assert all(entry.actor_id for entry in entries)


async def test_editing_an_outdated_version_is_refused(admin: AsyncClient) -> None:
    rule = (await admin.post("/api/rules", json=new_rule())).json()
    path = f"/api/rules/{rule['id']}"
    assert (await admin.put(path, json=new_rule(version=1))).status_code == 200
    assert (await admin.put(path, json=new_rule(version=1))).status_code == 409


async def test_names_are_unique(admin: AsyncClient) -> None:
    rule = new_rule()
    other = (await admin.post("/api/rules", json=rule)).json()
    assert (await admin.post("/api/rules", json=rule)).status_code == 409
    second = (await admin.post("/api/rules", json=new_rule())).json()
    clash = await admin.put(f"/api/rules/{second['id']}", json=rule | {"version": 1})
    assert clash.status_code == 409
    assert (await admin.get(f"/api/rules/{second['id']}")).json() == second
    assert (await admin.get(f"/api/rules/{other['id']}")).json() == other


async def test_unknown_rule_is_404(admin: AsyncClient) -> None:
    path = f"/api/rules/{uuid4()}"
    assert (await admin.get(path)).status_code == 404
    assert (await admin.put(path, json=new_rule(version=1))).status_code == 404
    assert (await admin.patch(f"{path}/status", json={"enabled": True})).status_code == 404


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "  "},
        {"name": "x" * 101},
        {"name": "a\x00b"},
        {"category": "other"},
        {"outcome": "allow"},
        {"condition": {"all": []}},
        {"condition": {"all": [{"field": "secret", "op": "gt", "value": 1}]}},
        {"event_type": "login"},  # logins have no amount
        {"extra": 1},
    ],
)
async def test_invalid_rules_are_rejected(admin: AsyncClient, changes: dict[str, Any]) -> None:
    assert (await admin.post("/api/rules", json=new_rule(**changes))).status_code == 422


async def test_seeding_again_adds_no_rules(session: AsyncSession) -> None:
    assert not any((await seed_rules(session)).values())


async def test_seeding_after_an_update_adds_only_the_new_rules(session: AsyncSession) -> None:
    """As if this database was made by Version 1, and an admin then renamed a starter rule."""
    new = {
        "Money passed on quickly",
        "Unusual amount to a new payee",
        "Extra check not passed",
        "Several extra checks not passed",
        "Confirmed mule",
    }
    for name in new:
        rule = (await session.scalars(select(Rule).where(Rule.name == name))).one()
        await session.execute(delete(RuleVersion).where(RuleVersion.rule_id == rule.id))
        await session.delete(rule)
    renamed = (await session.scalars(select(Rule).where(Rule.name == "High amount"))).one()
    renamed.name = f"Renamed {uuid4()}"
    await session.flush()

    created = await seed_rules(session)
    assert {name for name, added in created.items() if added} == new
    assert not await session.scalar(select(Rule).where(Rule.name == "High amount"))


async def test_seeding_leaves_an_admins_rule_with_the_same_name_alone(
    session: AsyncSession,
) -> None:
    rule = (await session.scalars(select(Rule).where(Rule.name == "Confirmed mule"))).one()
    await session.execute(delete(RuleVersion).where(RuleVersion.rule_id == rule.id))
    assert (await seed_rules(session))["Confirmed mule"] is False
