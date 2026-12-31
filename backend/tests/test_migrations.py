import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text

from alembic import command
from app.core.config import Settings
from app.core.database import create_engine
from app.core.migrations import alembic_config
from tests.databases import recreate_database


def test_migrations_match_models_and_are_reversible(settings: Settings) -> None:
    own = settings.model_copy(update={"postgres_db": "riskshield_test_migrations"})
    recreate_database(own)
    config = alembic_config(own)
    command.upgrade(config, "head")
    command.check(config)  # raises if a model change has no migration
    command.downgrade(config, "base")
    command.upgrade(config, "head")


# Each payment's payee says what it is. cust_1 pays them all.
PAYMENTS_BEFORE_TRANSFERS = """
WITH people AS (
    INSERT INTO users (email, password_hash, role) VALUES ('a@example.com', 'x', 'admin')
    RETURNING id
), key AS (
    INSERT INTO api_keys (name, key_hash) VALUES ('k', repeat('a', 64)) RETURNING id
), customer AS (
    INSERT INTO customers (external_ref) VALUES ('cust_1') RETURNING id
), device AS (
    INSERT INTO devices (external_ref) VALUES ('dev_1') RETURNING id
), wanted (payee, outcome, case_status) AS (
    VALUES ('allowed', 'allow', NULL), ('challenged', 'challenge', NULL),
           ('approved', 'hold', 'approved'), ('unblocked', 'block', 'approved'),
           ('open', 'hold', 'open'), ('rejected', 'hold', 'rejected'), ('cust_1', 'allow', NULL)
), saved AS (
    INSERT INTO events (api_key_id, idempotency_key, request_hash, type, customer_id, device_id,
                        amount_paise, payee_ref, occurred_at, received_at)
    SELECT key.id, payee, repeat('b', 64), 'payment', customer.id, device.id, 500, payee,
           '2026-01-01Z', '2026-01-01Z'
    FROM wanted, key, customer, device
    RETURNING id, payee_ref
), decided AS (
    INSERT INTO decisions (event_id, outcome, reasons, facts, latency_ms)
    SELECT saved.id, outcome, '[]', '{}', 1 FROM saved JOIN wanted ON payee = payee_ref
    RETURNING id, event_id
)
INSERT INTO cases (decision_id, status, resolved_by, resolved_at)
SELECT decided.id, case_status,
       CASE WHEN case_status <> 'open' THEN people.id END,
       CASE WHEN case_status <> 'open' THEN timestamptz '2026-01-02Z' END
FROM decided JOIN saved ON saved.id = event_id JOIN wanted ON payee = payee_ref, people
WHERE case_status IS NOT NULL
"""


def run(settings: Settings, sql: str) -> list[Any]:
    async def execute() -> list[Any]:
        engine = create_engine(settings.database_url)
        async with engine.begin() as connection:
            result = await connection.execute(text(sql))
            rows = list(result) if result.returns_rows else []
        await engine.dispose()
        return rows

    return asyncio.run(execute())


def test_earlier_payments_get_transfers_and_verdicts(settings: Settings) -> None:
    own = settings.model_copy(update={"postgres_db": "riskshield_test_backfill"})
    recreate_database(own)
    config = alembic_config(own)

    command.upgrade(config, "1b287ffa0acf")
    run(own, PAYMENTS_BEFORE_TRANSFERS)
    command.upgrade(config, "head")

    received, approved = datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC)
    all_transfers = "SELECT payee_ref, payer_ref, amount_paise, moved_at FROM transfers ORDER BY 1"
    transfers = [
        ("allowed", "cust_1", 500, received),
        ("approved", "cust_1", 500, approved),
        ("challenged", "cust_1", 500, received),
    ]
    assert [tuple(row) for row in run(own, all_transfers)] == transfers

    # Cases resolved before payments had verdicts.
    assert [
        tuple(row)
        for row in run(
            own,
            "SELECT payee_ref, r.verdict, r.source, r.created_at, u.email"
            " FROM payment_reviews r JOIN decisions d ON d.id = r.decision_id"
            " JOIN events e ON e.id = d.event_id JOIN users u ON u.id = r.reviewed_by ORDER BY 1",
        )
    ] == [
        ("approved", "genuine", "case", approved, "a@example.com"),
        ("rejected", "fraud", "case", approved, "a@example.com"),
        ("unblocked", "genuine", "case", approved, "a@example.com"),
    ]
    # Nor did a verdict say which device the payment came from.
    devices = run(
        own,
        "SELECT external_ref, count(*) FROM payment_reviews JOIN devices ON devices.id = device_id"
        " GROUP BY 1",
    )
    assert [tuple(row) for row in devices] == [("dev_1", 3)]
    # Nor did a held payment wait for only so long.
    waits = run(
        own,
        "SELECT payee_ref, decide_by - c.created_at FROM cases c JOIN decisions d"
        " ON d.id = decision_id JOIN events e ON e.id = event_id ORDER BY 1",
    )
    day = timedelta(hours=24)
    assert [tuple(row) for row in waits] == [
        ("approved", day),
        ("open", day),
        ("rejected", day),
        ("unblocked", None),
    ]

    # Before that, approving a blocked payment counted it as sent.
    command.downgrade(config, "d47a0c9e65b1")
    unblocked = ("unblocked", "cust_1", 500, approved)
    assert [tuple(row) for row in run(own, all_transfers)] == [*transfers, unblocked]


def test_payments_without_a_decision_time_survive_going_back(settings: Settings) -> None:
    own = settings.model_copy(update={"postgres_db": "riskshield_test_backfill"})
    recreate_database(own)
    config = alembic_config(own)
    command.upgrade(config, "9c1f4e6a2d70")
    run(own, PAYMENTS_BEFORE_TRANSFERS)
    command.upgrade(config, "head")
    run(own, "UPDATE decisions SET latency_ms = NULL WHERE outcome = 'allow'")
    command.downgrade(config, "3fa8c07b51de")
    times = run(own, "SELECT outcome, latency_ms FROM decisions WHERE outcome <> 'hold'")
    assert {tuple(row) for row in times} == {("allow", 0), ("challenge", 1), ("block", 1)}


def test_going_back_counts_every_extra_check_as_passed(settings: Settings) -> None:
    """As versions before check results did."""
    own = settings.model_copy(update={"postgres_db": "riskshield_test_backfill"})
    recreate_database(own)
    config = alembic_config(own)
    command.upgrade(config, "head")
    # One failed and one passed. Nobody has said how the third ended. The last one pays cust_1.
    names = ["failed", "passed", "unknown", "cust_1"]
    payments = PAYMENTS_BEFORE_TRANSFERS
    start, end = payments.index("VALUES ('allowed'"), payments.index("\n), saved AS")
    rows = ", ".join(f"('{name}', 'challenge', NULL)" for name in names)
    run(own, payments[:start] + f"VALUES {rows}" + payments[end:])
    run(
        own,
        "INSERT INTO extra_checks (decision_id, customer_id, result, went_ahead)"
        " SELECT d.id, customer_id, CASE payee_ref WHEN 'passed' THEN 'passed' ELSE 'failed' END,"
        " payee_ref = 'passed' FROM decisions d JOIN events e ON e.id = event_id"
        " WHERE payee_ref <> 'unknown'",
    )
    run(
        own,
        "INSERT INTO transfers SELECT d.id, 'cust_1', payee_ref, amount_paise, received_at"
        " FROM decisions d JOIN events e ON e.id = event_id"
        " WHERE payee_ref IN ('passed', 'unknown')",
    )
    command.downgrade(config, "b81f6d0c92e5")
    moved = run(own, "SELECT payer_ref, payee_ref, amount_paise, moved_at FROM transfers")
    at = datetime(2026, 1, 1, tzinfo=UTC)
    assert sorted(tuple(row) for row in moved) == [
        ("cust_1", name, 500, at) for name in ("failed", "passed", "unknown")
    ]


def test_earlier_checks_belong_to_a_customer(settings: Settings) -> None:
    """And they were cleared when the customer passed one, or when staff approved a payment."""
    own = settings.model_copy(update={"postgres_db": "riskshield_test_backfill"})
    recreate_database(own)
    config = alembic_config(own)
    command.upgrade(config, "c27d94a5f0e3")
    run(own, PAYMENTS_BEFORE_TRANSFERS)
    # Somebody else's, to see that the two aren't mixed up. Nobody has cleared theirs.
    run(own, "INSERT INTO customers (external_ref) VALUES ('cust_2')")
    run(
        own,
        "UPDATE events SET customer_id = (SELECT id FROM customers WHERE external_ref = 'cust_2')"
        " WHERE payee_ref = 'open'",
    )

    def cleared() -> list[tuple[Any, ...]]:
        command.upgrade(config, "d4e80b3c61f7")
        found = run(own, "SELECT external_ref, checks_cleared_at FROM customers ORDER BY 1")
        command.downgrade(config, "c27d94a5f0e3")
        return [tuple(row) for row in found]

    # The time that staff approved two payments. A rejected one doesn't count.
    approved, passed = datetime(2026, 1, 2, tzinfo=UTC), datetime(2026, 1, 3, tzinfo=UTC)
    run(own, "UPDATE cases SET resolved_at = '2026-01-09Z' WHERE status = 'rejected'")
    assert cleared() == [("cust_1", approved), ("cust_2", None)]
    run(
        own,
        "INSERT INTO extra_checks (decision_id, result, went_ahead, created_at)"
        " SELECT d.id, CASE payee_ref WHEN 'challenged' THEN 'passed' ELSE 'failed' END,"
        " payee_ref = 'challenged',"
        " CASE payee_ref WHEN 'challenged' THEN '2026-01-03Z' ELSE '2026-01-08Z' END::timestamptz"
        " FROM decisions d JOIN events e ON e.id = event_id"
        " WHERE payee_ref IN ('challenged', 'allowed', 'open')",
    )
    assert cleared() == [("cust_1", passed), ("cust_2", None)]
    command.upgrade(config, "head")
    owners = run(
        own,
        "SELECT payee_ref, external_ref FROM extra_checks x JOIN customers c ON c.id = customer_id"
        " JOIN decisions d ON d.id = decision_id JOIN events e ON e.id = event_id ORDER BY 1",
    )
    assert [tuple(row) for row in owners] == [
        ("allowed", "cust_1"),
        ("challenged", "cust_1"),
        ("open", "cust_2"),
    ]


def test_mule_rules_survive_going_back(settings: Settings) -> None:
    own = settings.model_copy(update={"postgres_db": "riskshield_test_backfill"})
    recreate_database(own)
    config = alembic_config(own)
    command.upgrade(config, "head")
    run(
        own,
        "INSERT INTO rules (name, category, event_type, condition, outcome)"
        " VALUES ('r', 'mule_account', 'payment', '{}', 'hold')",
    )
    command.downgrade(config, "92c58c46a9cb")
    assert [tuple(row) for row in run(own, "SELECT name, category FROM rules")] == [
        ("r", "transaction_fraud")
    ]


TAKEN_BEFORE_HOLDERS = """
WITH people AS (
    INSERT INTO users (email, password_hash, role)
    SELECT name || '@example.com', 'x', 'analyst' FROM unnest(ARRAY['first', 'last']) name
    RETURNING id, email
), key AS (
    INSERT INTO api_keys (name, key_hash) VALUES ('k', repeat('a', 64)) RETURNING id
), customer AS (
    INSERT INTO customers (external_ref)
    VALUES ('two people'), ('one person'), ('forgotten'), ('nobody') RETURNING id, external_ref
), device AS (
    INSERT INTO devices (external_ref) VALUES ('dev_1') RETURNING id
), wanted (number, name, status, person, minutes) AS (
    VALUES (1, 'two people', 'open', 'first', 30), (2, 'two people', 'open', 'last', 60),
           (3, 'two people', 'open', NULL, NULL), (4, 'one person', 'open', 'first', 30),
           (5, 'one person', 'approved', NULL, NULL), (6, 'forgotten', 'open', 'first', -1),
           (7, 'nobody', 'open', NULL, NULL)
), saved AS (
    INSERT INTO events (api_key_id, idempotency_key, request_hash, type, customer_id, device_id,
                        amount_paise, payee_ref, occurred_at)
    SELECT key.id, number, repeat('b', 64), 'payment', customer.id, device.id, 500, 'p', now()
    FROM wanted JOIN customer ON external_ref = name, key, device
    RETURNING id, idempotency_key
), decided AS (
    INSERT INTO decisions (event_id, outcome, reasons, facts, latency_ms)
    SELECT id, 'hold', '[]', '{}', 1 FROM saved
    RETURNING id, event_id
)
INSERT INTO cases (decision_id, status, resolved_by, resolved_at, taken_by, taken_until)
SELECT decided.id, status,
       CASE WHEN status <> 'open' THEN (SELECT min(id::text)::uuid FROM people) END,
       CASE WHEN status <> 'open' THEN now() END,
       people.id, now() + minutes * interval '1 minute'
FROM decided JOIN saved ON saved.id = event_id JOIN wanted ON number::text = idempotency_key
LEFT JOIN people ON email = person || '@example.com'
"""
HOLDERS = """
SELECT c.external_ref, split_part(u.email, '@', 1),
       round(extract(epoch FROM h.taken_until - now()) / 60)
FROM case_holders h JOIN customers c ON c.id = h.customer_id JOIN users u ON u.id = h.taken_by
ORDER BY 1
"""
TAKEN = """
SELECT c.external_ref, k.status, split_part(u.email, '@', 1), count(*)
FROM cases k JOIN decisions d ON d.id = k.decision_id JOIN events e ON e.id = d.event_id
JOIN customers c ON c.id = e.customer_id LEFT JOIN users u ON u.id = k.taken_by
GROUP BY 1, 2, 3 ORDER BY 1, 2
"""


def test_taken_cases_stay_with_the_person(settings: Settings) -> None:
    own = settings.model_copy(update={"postgres_db": "riskshield_test_backfill"})
    recreate_database(own)
    config = alembic_config(own)
    command.upgrade(config, "9c1f4e6a2d70")
    run(own, TAKEN_BEFORE_HOLDERS)
    command.upgrade(config, "head")
    # The one who took theirs last has all of them.
    assert [tuple(row) for row in run(own, HOLDERS)] == [
        ("one person", "first", 30),
        ("two people", "last", 60),
    ]
    wrong = """
        SELECT count(*), count(*) FILTER (WHERE k.customer_id <> e.customer_id)
        FROM cases k JOIN decisions d ON d.id = k.decision_id JOIN events e ON e.id = d.event_id
    """
    assert [tuple(row) for row in run(own, wrong)] == [(7, 0)]

    command.downgrade(config, "9c1f4e6a2d70")
    assert [tuple(row) for row in run(own, TAKEN)] == [
        ("forgotten", "open", None, 1),
        ("nobody", "open", None, 1),
        ("one person", "approved", None, 1),
        ("one person", "open", "first", 1),
        ("two people", "open", "last", 3),
    ]


def test_going_back_removes_only_alerts_about_rules(settings: Settings) -> None:
    own = settings.model_copy(update={"postgres_db": "riskshield_test_backfill"})
    recreate_database(own)
    config = alembic_config(own)
    command.upgrade(config, "head")
    run(
        own,
        "INSERT INTO alerts (kind, message, details)"
        " SELECT kind, 'x', '{}' FROM unnest(ARRAY['kill_switch', 'rule_waiting', 'rule_applied'])"
        " AS kind",
    )
    command.downgrade(config, "a94c2e7d1b36")
    assert [row.kind for row in run(own, "SELECT kind FROM alerts")] == ["kill_switch"]
