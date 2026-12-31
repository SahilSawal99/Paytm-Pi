"""The API for the browser tests, on a fresh database. Started by Playwright."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from threading import Thread
from uuid import UUID

import pretend_claude
import uvicorn
from fastapi import FastAPI, Request
from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from alembic import command
from app import summaries
from app.__main__ import KEEP_ALIVE_SECONDS
from app.api.dependencies import get_app_settings
from app.core.config import SeedSettings, Settings, SummarySettings
from app.core.database import create_engine
from app.core.migrations import alembic_config
from app.core.security import hash_password
from app.main import create_app
from app.models import (
    Alert,
    ApiKey,
    Case,
    Customer,
    CustomerDevice,
    Device,
    PaymentStop,
    Rule,
    RuleChange,
    User,
)
from app.seed import PastPayment, add_past_payments, seed_all
from app.services.alerts import kill_switch_used
from app.services.rules import snapshot
from tests.databases import recreate_database


async def seed(settings: Settings) -> None:
    engine = create_engine(settings.database_url)
    async with AsyncSession(engine) as session, session.begin():
        await seed_all(session, SeedSettings())
        await add_history(session, "e2e_regular", "e2e_landlord", [4_000, 100, 250, 900, 60])
        # They know their payee, so a large payment to it is challenged and not held.
        for customer in ("e2e_shopper_1", "e2e_shopper_2", "e2e_shopper_3"):
            await add_history(session, customer, "e2e_garage", [1_000])
        # Each is for one test, because their passwords change.
        await add_staff(
            session, "e2e-newcomer", temporary_until=datetime.now(UTC) + timedelta(days=3)
        )
        await add_staff(session, "e2e-changer")
        # Approves what the first admin asks for.
        await add_staff(session, "e2e-approver", role="admin")
        await add_alerts(session)
        await add_alerts_about_rules(session)
    await engine.dispose()


async def add_staff(
    session: AsyncSession,
    name: str,
    temporary_until: datetime | None = None,
    role: str = "analyst",
) -> None:
    session.add(
        User(
            email=f"{name}@riskshield.example",
            password_hash=await hash_password(f"{name}-pass"),
            password_expires_at=temporary_until,
            role=role,
        )
    )


async def add_alerts(session: AsyncSession) -> None:
    """One of each kind, and each with another end. Nothing looks for new ones in these tests."""
    now = datetime.now(UTC)
    rule = (await session.scalars(select(Rule).where(Rule.name == "High amount"))).one()
    details = {
        "customers_paying": 200,
        "customers_stopped": 24,
        "usual_customers_paying": 10_000,
        "usual_customers_stopped": 200,
        "rule_id": str(rule.id),
        "rule": rule.name,
    }
    message = "24 customers had a payment held or blocked."
    session.add_all(
        [
            Alert(
                kind="many_stopped",
                message=message,
                details=details,
                created_at=now - timedelta(days=2),
            ),
            Alert(
                kind="cases_waiting",
                message="3 cases have been open for more than 4 hours. Nobody has taken 2 of them."
                " The oldest has waited 6 hours.",
                details={"cases": 3, "not_taken": 2},
                created_at=now - timedelta(minutes=5),
            ),
        ]
    )

    key = await session.scalar(select(ApiKey.id))
    analyst = await session.scalar(select(User.id).where(User.role == "analyst").limit(1))
    customers = [Customer(external_ref=f"e2e_alert_{name}") for name in ("by_app", "by_staff")]
    session.add_all(customers)
    await session.flush()
    session.add(PaymentStop(customer_id=customers[0].id, stopped=True, api_key_id=key))
    await session.flush()
    session.add(PaymentStop(customer_id=customers[1].id, stopped=True, changed_by=analyst))
    await session.flush()
    alert = await kill_switch_used(session, datetime.now(UTC))
    assert alert
    alert.sent_at = now


async def add_alerts_about_rules(session: AsyncSession) -> None:
    """Both are over, so they change nothing for the tests of the rules."""
    now = datetime.now(UTC)
    rule = (await session.scalars(select(Rule).where(Rule.name == "Too many payments"))).one()
    is_approver = User.email == "e2e-approver@riskshield.example"
    approver = await session.scalar(select(User.id).where(is_approver))
    asker = await session.scalar(select(User.id).where(User.role == "admin", ~is_approver))
    about = {
        "rule_id": rule.id,
        "rule_version": 1,
        "snapshot": snapshot(rule) | {"enabled": False},
        "reason": "Fewer false alarms",
        "asked_by": asker,
        "created_at": now - timedelta(days=3),
        "closed_at": now - timedelta(days=2),
    }
    waited = RuleChange(status="withdrawn", applied_first=False, **about)
    applied = RuleChange(
        status="approved",
        applied_first=True,
        applied_version=100,
        decided_by=approver,
        maybe_one_person=False,
        **about,
    )
    session.add_all([waited, applied])
    await session.flush()
    for kind, change in (("rule_waiting", waited), ("rule_applied", applied)):
        session.add(
            Alert(
                kind=kind,
                message="Made up for the tests.",
                details={"change_ids": [str(change.id)]},
                created_at=now - timedelta(days=3),
            )
        )


async def add_history(
    session: AsyncSession, customer_ref: str, payee: str, rupees: list[int]
) -> None:
    """One payment a day, until 10 days ago, from a device they have used for a month."""
    customer = Customer(external_ref=customer_ref)
    device = Device(external_ref=f"dev_{customer_ref}")
    session.add_all([customer, device])
    await session.flush()
    now = datetime.now(UTC)
    first_seen = now - timedelta(days=30)
    session.add(
        CustomerDevice(customer_id=customer.id, device_id=device.id, first_seen_at=first_seen)
    )
    await add_past_payments(
        session,
        [
            PastPayment(
                customer.id, device.id, customer_ref, payee, amount * 100, now - timedelta(days=ago)
            )
            for ago, amount in enumerate(rupees, start=10)
        ],
    )


def let_tests_pass_the_time(app: FastAPI) -> None:
    @app.post("/e2e/expire/{decision_id}", status_code=204)
    async def expire(decision_id: UUID) -> None:
        """As if nobody had decided on this held payment for a day."""
        async with AsyncSession(app.state.engine) as session, session.begin():
            await session.execute(
                update(Case).where(Case.decision_id == decision_id).values(decide_by=func.now())
            )


def let_tests_need_approval(app: FastAPI, settings: Settings) -> None:
    """Changes to rules need it only in browsers with this cookie. The other tests run meanwhile."""

    def settings_for(request: Request) -> Settings:
        return settings.model_copy(
            update={"rule_approvals": "e2e_rule_approvals" in request.cookies}
        )

    app.dependency_overrides[get_app_settings] = settings_for


def write_summaries(settings: Settings) -> None:
    """As beside the real API, but with the pretend Claude, so these tests never cost anything."""
    # Slow enough for the tests to see that it is being written.
    claude = pretend_claude.server_for(0, seconds=1)
    Thread(target=claude.serve_forever, daemon=True).start()
    # All of it is given here, because .env may have a real key.
    pretend = SummarySettings(
        claude_api_key=SecretStr("pretend"),
        claude_model="pretend",
        claude_requests_per_day=1_000,
        claude_url=f"http://127.0.0.1:{claude.server_port}",
    )
    Thread(target=asyncio.run, args=[summaries.run(settings, pretend)], daemon=True).start()


def main() -> None:
    base = Settings()
    settings = base.model_copy(
        update={
            "postgres_db": "riskshield_test_e2e",
            "redis_url": base.redis_url.rsplit("/", 1)[0] + "/14",
        }
    )
    recreate_database(settings)
    command.upgrade(alembic_config(settings), "head")
    asyncio.run(seed(settings))
    app = create_app(settings)
    let_tests_pass_the_time(app)
    let_tests_need_approval(app, settings)
    write_summaries(settings)
    uvicorn.run(
        app,
        port=int(os.environ["E2E_PORT"]),
        log_level="warning",
        timeout_keep_alive=KEEP_ALIVE_SECONDS,
    )


if __name__ == "__main__":
    main()
