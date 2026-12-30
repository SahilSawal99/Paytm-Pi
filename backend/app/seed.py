"""Create the first accounts, API key, rules and demo customers: uv run python -m app.seed

Safe to run again. Anything that already exists is left as it is.
"""

import asyncio
from datetime import timedelta

from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.decisions import hash_api_key
from app.core.config import SeedSettings, get_settings
from app.core.database import create_engine
from app.core.security import hash_password
from app.models import ApiKey, Customer, CustomerDevice, Device, Rule, RuleVersion, User
from app.models.enums import EventType, Outcome, Role, RuleCategory
from app.rules.conditions import Condition, ConditionGroup, Operator
from app.rules.fields import FieldName
from app.schemas.rules import RuleCreate
from app.services.rules import add_rule

RUPEE = 100  # paise

# The simulator uses these customers: cust_0001 with dev_0001, and so on.
DEMO_CUSTOMERS = 200

SEED_RULES = [
    RuleCreate(
        name="New device, large amount",
        category=RuleCategory.ACCOUNT_TAKEOVER,
        event_type=EventType.PAYMENT,
        condition=ConditionGroup(
            all=[
                Condition(field=FieldName.DEVICE_AGE_HOURS, op=Operator.LT, value=24),
                Condition(field=FieldName.AMOUNT_PAISE, op=Operator.GTE, value=20_000 * RUPEE),
            ]
        ),
        outcome=Outcome.HOLD,
    ),
    RuleCreate(
        name="Repeated failed logins",
        category=RuleCategory.ACCOUNT_TAKEOVER,
        event_type=EventType.PAYMENT,
        condition=ConditionGroup(
            all=[Condition(field=FieldName.FAILED_LOGINS_30M, op=Operator.GTE, value=5)]
        ),
        outcome=Outcome.HOLD,
    ),
    RuleCreate(
        name="Many accounts on one device",
        category=RuleCategory.PROMO_ABUSE,
        event_type=EventType.PROMO,
        condition=ConditionGroup(
            all=[Condition(field=FieldName.ACCOUNTS_ON_DEVICE_24H, op=Operator.GTE, value=5)]
        ),
        outcome=Outcome.BLOCK,
    ),
    RuleCreate(
        name="High amount",
        category=RuleCategory.TRANSACTION_FRAUD,
        event_type=EventType.PAYMENT,
        condition=ConditionGroup(
            all=[Condition(field=FieldName.AMOUNT_PAISE, op=Operator.GTE, value=50_000 * RUPEE)]
        ),
        outcome=Outcome.CHALLENGE,
    ),
    RuleCreate(
        name="Too many payments",
        category=RuleCategory.TRANSACTION_FRAUD,
        event_type=EventType.PAYMENT,
        condition=ConditionGroup(
            all=[Condition(field=FieldName.PAYMENTS_10M, op=Operator.GT, value=10)]
        ),
        outcome=Outcome.BLOCK,
    ),
    RuleCreate(
        name="Money passed on quickly",
        category=RuleCategory.MULE_ACCOUNT,
        event_type=EventType.PAYMENT,
        condition=ConditionGroup(
            all=[
                Condition(field=FieldName.SENDERS_24H, op=Operator.GTE, value=5),
                Condition(
                    field=FieldName.RECEIVED_24H_PAISE, op=Operator.GTE, value=25_000 * RUPEE
                ),
                Condition(field=FieldName.PASSED_ON_PERCENT_24H, op=Operator.GTE, value=80),
                Condition(field=FieldName.PAYER_CLEARED, op=Operator.EQ, value=0),
            ]
        ),
        outcome=Outcome.HOLD,
    ),
    RuleCreate(
        name="Unusual amount to a new payee",
        category=RuleCategory.TRANSACTION_FRAUD,
        event_type=EventType.PAYMENT,
        condition=ConditionGroup(
            all=[
                Condition(field=FieldName.NEW_PAYEE, op=Operator.EQ, value=1),
                Condition(
                    field=FieldName.SENT_TO_NEW_PAYEES_24H_PAISE,
                    op=Operator.GTE,
                    value=10_000 * RUPEE,
                ),
                Condition(field=FieldName.TIMES_LARGEST_PAYMENT_90D, op=Operator.GTE, value=2),
                Condition(field=FieldName.EARLIER_PAYMENTS_90D, op=Operator.GTE, value=5),
            ]
        ),
        outcome=Outcome.HOLD,
    ),
    RuleCreate(
        name="Confirmed mule",
        category=RuleCategory.MULE_ACCOUNT,
        event_type=EventType.PAYMENT,
        condition=ConditionGroup(
            all=[Condition(field=FieldName.CONFIRMED_MULE, op=Operator.EQ, value=1)]
        ),
        outcome=Outcome.BLOCK,
    ),
]


async def seed_users(session: AsyncSession, seed: SeedSettings) -> dict[str, bool]:
    """Returns each email and whether it was created."""
    accounts = [
        (seed.seed_admin_email, seed.seed_admin_password, Role.ADMIN),
        (seed.seed_analyst_email, seed.seed_analyst_password, Role.ANALYST),
    ]
    created: dict[str, bool] = {}
    for raw_email, password, role in accounts:
        email = raw_email.strip().lower()
        password_hash = hash_password(password.get_secret_value())
        result = await session.scalar(
            insert(User)
            .values(email=email, password_hash=password_hash, role=role)
            .on_conflict_do_nothing(index_elements=[User.email])
            .returning(User.id)
        )
        created[email] = result is not None
    return created


async def seed_api_key(session: AsyncSession, key: SecretStr) -> bool:
    result = await session.scalar(
        insert(ApiKey)
        .values(name="simulator", key_hash=hash_api_key(key.get_secret_value()))
        .on_conflict_do_nothing(index_elements=[ApiKey.name])
        .returning(ApiKey.id)
    )
    return result is not None


async def seed_rules(session: AsyncSession) -> dict[str, bool]:
    """Returns each starter rule and whether it was created.

    The first version of every starter rule is kept with nobody as its author. Looking there
    means a newer release adds only its new rules, and ones an admin renamed don't come back.
    """
    seeded_before = await session.scalars(
        select(RuleVersion.snapshot["name"].astext).where(RuleVersion.changed_by.is_(None))
    )
    taken = {*seeded_before, *await session.scalars(select(Rule.name))}
    created: dict[str, bool] = {}
    for rule in SEED_RULES:
        created[rule.name] = rule.name not in taken
        if created[rule.name]:
            await add_rule(session, rule, changed_by=None)
    return created


async def seed_demo_customers(session: AsyncSession) -> bool:
    """Made-up customers who have each used one device for 30 to 229 days.

    Without them every device would look new, and ordinary large payments would be held.
    """
    created = False
    for number in range(1, DEMO_CUSTOMERS + 1):
        first_seen = func.now() - timedelta(days=29 + number)
        customer_id = await session.scalar(
            insert(Customer)
            .values(external_ref=f"cust_{number:04}", created_at=first_seen)
            .on_conflict_do_nothing(index_elements=[Customer.external_ref])
            .returning(Customer.id)
        )
        device_id = await session.scalar(
            insert(Device)
            .values(external_ref=f"dev_{number:04}", first_seen_at=first_seen)
            .on_conflict_do_nothing(index_elements=[Device.external_ref])
            .returning(Device.id)
        )
        if customer_id and device_id:
            created = True
            session.add(
                CustomerDevice(
                    customer_id=customer_id,
                    device_id=device_id,
                    first_seen_at=first_seen,
                    last_seen_at=func.now() - timedelta(days=2),
                )
            )
    return created


async def seed_all(session: AsyncSession, seed: SeedSettings) -> dict[str, bool]:
    """Returns each item and whether it was created."""
    return {
        **await seed_users(session, seed),
        "API key 'simulator'": await seed_api_key(session, seed.seed_api_key),
        **{f"Rule '{name}'": new for name, new in (await seed_rules(session)).items()},
        f"{DEMO_CUSTOMERS} demo customers": await seed_demo_customers(session),
    }


async def main() -> None:
    engine = create_engine(get_settings().database_url)
    async with AsyncSession(engine) as session, session.begin():
        results = await seed_all(session, SeedSettings())
    await engine.dispose()
    for item, created in results.items():
        print(f"{item}: {'created' if created else 'already there, unchanged'}")


if __name__ == "__main__":
    asyncio.run(main())
