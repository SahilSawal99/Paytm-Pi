"""Noticing what needs a person, and saving it as an alert. app/alerts.py then sends it.

Each check gets the time to look from, and saves at most one alert.
"""

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, and_, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Alert, Case, Customer, Decision, Event, PaymentStop, Rule, RuleChange
from app.models.enums import AlertKind, EventType, RuleChangeStatus
from app.services.case_status import is_open
from app.services.cases import is_holder
from app.services.rule_changes import WAITS_FOR
from app.services.verdicts import STOPPED

TITLES = {
    AlertKind.MANY_STOPPED: "Many payments stopped",
    AlertKind.KILL_SWITCH: "Kill switch used",
    AlertKind.CASES_WAITING: "Cases waiting",
    AlertKind.RULE_WAITING: "Rule change waiting",
    AlertKind.RULE_APPLIED: "Rule changed without approval",
}

# An alert that Slack hasn't accepted by then stays unsent. It would be old news.
KEEP_TRYING = timedelta(hours=1)
# What the program calls itself in PostgreSQL, so that the dashboard can tell whether it runs.
PROGRAM = "riskshield alerts"

# Many: at least this many customers in this much time, and this many times the usual share.
WINDOW = timedelta(minutes=15)
MANY_CUSTOMERS = 10
TIMES_USUAL = 3
USUAL_PERIOD = timedelta(days=7)
MANY_STOPPED_AGAIN_AFTER = timedelta(hours=1)

CASES_AGAIN_AFTER = timedelta(hours=4)

# Finds what happened while this wasn't running, but nothing that is long over.
KILL_SWITCH_SINCE = timedelta(hours=24)
ACCOUNTS_SHOWN = 5
RULES_SHOWN = 5

# Held or blocked by a rule. A stop by the customer is the only reason without one, and has an
# alert of its own.
_BY_RULE = and_(Decision.outcome.in_(STOPPED), ~Decision.reasons.contains([{"rule_id": None}]))


async def many_payments_stopped(session: AsyncSession, now: datetime) -> Alert | None:
    """Counts customers, not payments, so that one customer who keeps trying isn't many."""
    since = now - WINDOW
    paying, stopped = await _count_customers(session, since, now)
    if stopped < MANY_CUSTOMERS or await _has_alert(
        session, AlertKind.MANY_STOPPED, now - MANY_STOPPED_AGAIN_AFTER
    ):
        return None
    # Takes longer, so only now.
    usual_paying, usual_stopped = await _count_customers(session, now - USUAL_PERIOD, since)
    if stopped * usual_paying < TIMES_USUAL * usual_stopped * paying:
        return None

    # The strongest reason comes first.
    rule_id, rule = (Decision.reasons[0][key].astext for key in ("rule_id", "rule"))
    customers = func.count(Event.customer_id.distinct())
    top = (
        await session.execute(
            select(rule_id.label("rule_id"), rule.label("rule"), customers.label("customers"))
            .join(Event, Event.id == Decision.event_id)
            .where(_payments_between(since, now), _BY_RULE)
            .group_by(rule_id, rule)
            .order_by(customers.desc(), rule)
            .limit(1)
        )
    ).one()
    if usual_stopped:
        times = (stopped / paying) / (usual_stopped / usual_paying)
        usual = f"about {times:.0f} times the usual share"
    elif usual_paying:
        usual = "and normally there are none"
    else:
        usual = "and there are no earlier payments to compare with"
    minutes = WINDOW // timedelta(minutes=1)
    return _save(
        session,
        now,
        AlertKind.MANY_STOPPED,
        f"{stopped} customers had a payment held or blocked in the last {minutes} minutes, {usual}."
        f" The rule that stopped the most is “{top.rule}” ({_count(top.customers, 'customer')})."
        " This can be an attack, or a rule that is too strict.",
        {
            "customers_paying": paying,
            "customers_stopped": stopped,
            "usual_customers_paying": usual_paying,
            "usual_customers_stopped": usual_stopped,
            "rule_id": top.rule_id,
            "rule": top.rule,
            "rule_customers": top.customers,
        },
    )


async def kill_switch_used(session: AsyncSession, now: datetime) -> Alert | None:
    """All stops that no alert has mentioned yet."""
    since = now - KILL_SWITCH_SINCE
    mentioned = exists().where(
        Alert.kind == AlertKind.KILL_SWITCH,
        Alert.created_at >= since,
        Alert.details["stop_ids"].contains(func.jsonb_build_array(PaymentStop.id)),
    )
    stops = (
        await session.execute(
            select(
                PaymentStop.id,
                PaymentStop.api_key_id.is_not(None).label("by_customer"),
                Customer.external_ref,
            )
            .join(Customer, Customer.id == PaymentStop.customer_id)
            .where(PaymentStop.stopped, PaymentStop.created_at.between(since, now), ~mentioned)
            .order_by(PaymentStop.id)
        )
    ).all()
    if not stops:
        return None

    by_customer = sum(stop.by_customer for stop in stops)
    by_staff = len(stops) - by_customer
    if len(stops) == 1:
        message = "A customer stopped all their" if by_customer else "Staff stopped a customer's"
        message += " payments."
    else:
        who = f"{by_customer} by customers and {by_staff} by staff"
        if not by_customer or not by_staff:
            who = "all by staff" if by_staff else "all by customers"
        message = f"Payments were stopped {len(stops)} times, {who}."
    message += _account_ids([stop.external_ref for stop in stops])
    message += " Look at the latest payments: someone else may have made them."
    return _save(
        session,
        now,
        AlertKind.KILL_SWITCH,
        message,
        {
            "by_customer": by_customer,
            "by_staff": by_staff,
            "stop_ids": [str(stop.id) for stop in stops],
        },
    )


async def cases_waiting(session: AsyncSession, now: datetime, hours: int) -> Alert | None:
    free = func.count().filter(~exists().where(is_holder(now)))
    waiting, not_taken, oldest = (
        await session.execute(
            select(func.count(), free, func.min(Case.created_at)).where(
                is_open(now), Case.created_at < now - timedelta(hours=hours)
            )
        )
    ).one()
    if not waiting or await _has_alert(session, AlertKind.CASES_WAITING, now - CASES_AGAIN_AFTER):
        return None
    message = f"{_count(waiting, 'case')} {'has' if waiting == 1 else 'have'} been open for more"
    message += f" than {_count(hours, 'hour')}."
    if waiting == 1:
        message += f" {'Nobody' if not_taken else 'Someone'} has taken it."
    elif not_taken:
        message += f" Nobody has taken {'any' if not_taken == waiting else not_taken} of them."
    else:
        message += " Each of them has been taken."
    message += f" {'It' if waiting == 1 else 'The oldest'} has waited {_duration(now - oldest)}."
    return _save(
        session,
        now,
        AlertKind.CASES_WAITING,
        message,
        {
            "cases": waiting,
            "not_taken": not_taken,
            "hours": hours,
            "oldest_at": oldest.isoformat(),
        },
    )


async def rule_changes_waiting(session: AsyncSession, now: datetime) -> Alert | None:
    """Those that another admin can still approve."""
    in_time = RuleChange.created_at > now - WAITS_FOR
    changes = await _new_changes(
        session, now, AlertKind.RULE_WAITING, RuleChangeStatus.WAITING, in_time
    )
    if not changes:
        return None
    ids, rules = changes
    if len(ids) == 1:
        message = f"A change to the rule {rules} waits for another admin's approval."
    else:
        message = f"{len(ids)} changes to rules wait for another admin's approval: {rules}."
    return _save(session, now, AlertKind.RULE_WAITING, message, {"change_ids": ids})


async def rule_changes_applied(session: AsyncSession, now: datetime) -> Alert | None:
    """Those that count already, and that no other admin has looked at."""
    changes = await _new_changes(session, now, AlertKind.RULE_APPLIED, RuleChangeStatus.UNAPPROVED)
    if not changes:
        return None
    ids, rules = changes
    if len(ids) == 1:
        message = f"The rule {rules} was changed. Another admin has to look at it."
    else:
        message = f"{len(ids)} changes were made to rules: {rules}."
        message += " Another admin has to look at them."
    return _save(session, now, AlertKind.RULE_APPLIED, message, {"change_ids": ids})


async def _new_changes(
    session: AsyncSession,
    now: datetime,
    kind: AlertKind,
    status: RuleChangeStatus,
    *which: ColumnElement[bool],
) -> tuple[list[str], str] | None:
    """The IDs of changes that no alert has mentioned yet, and the names of their rules."""
    mentioned = exists().where(
        Alert.kind == kind,
        Alert.created_at >= RuleChange.created_at,
        Alert.details["change_ids"].contains(func.jsonb_build_array(RuleChange.id)),
    )
    changes = (
        await session.execute(
            select(RuleChange.id, Rule.name)
            .join(Rule, Rule.id == RuleChange.rule_id)
            .where(
                RuleChange.status == status,
                RuleChange.created_at <= now,
                ~mentioned,
                *which,
            )
            .order_by(RuleChange.id)
        )
    ).all()
    if not changes:
        return None
    names = [f"“{name}”" for name in dict.fromkeys(change.name for change in changes)]
    more = len(names) - RULES_SHOWN
    shown = ", ".join(names[:RULES_SHOWN]) + (f" and {more} more" if more > 0 else "")
    return [str(change.id) for change in changes], shown


def _payments_between(since: datetime, until: datetime) -> Any:
    return and_(
        Event.type == EventType.PAYMENT,
        # Not made-up history, which no rule has checked.
        Decision.latency_ms.is_not(None),
        Decision.created_at >= since,
        Decision.created_at < until,
    )


async def _count_customers(
    session: AsyncSession, since: datetime, until: datetime
) -> tuple[int, int]:
    """Those who paid, and those a rule stopped. Counts someone again in every new window, so that
    a week can be compared with a quarter of an hour.
    """
    in_window = (
        select(func.bool_or(_BY_RULE).label("stopped"))
        .join_from(Decision, Event, Event.id == Decision.event_id)
        .where(_payments_between(since, until))
        .group_by(Event.customer_id, func.date_bin(WINDOW, Decision.created_at, until))
        .subquery()
    )
    paying, stopped = (
        await session.execute(select(func.count(), func.count().filter(in_window.c.stopped)))
    ).one()
    return paying, stopped


async def _has_alert(session: AsyncSession, kind: AlertKind, since: datetime) -> bool:
    query = select(exists().where(Alert.kind == kind, Alert.created_at > since))
    return bool(await session.scalar(query))


def _save(
    session: AsyncSession, now: datetime, kind: AlertKind, message: str, details: dict[str, Any]
) -> Alert:
    alert = Alert(kind=kind, message=message, details=details, created_at=now)
    session.add(alert)
    return alert


def _account_ids(account_refs: list[str]) -> str:
    """Only the last 4 characters, and nothing of an ID so short that they would give it away.

    Of an ID such as 9876543210@upi, only the part that differs between customers.
    """
    names = [ref.partition("@")[0] for ref in account_refs]
    endings = list(dict.fromkeys(name[-4:] for name in names if len(name) > 8))
    if not endings:
        return ""
    if len(account_refs) == 1:
        return f" The account ID ends in {endings[0]}."
    shown, more = endings[:ACCOUNTS_SHOWN], len(endings) - ACCOUNTS_SHOWN
    return f" The account IDs end in {', '.join(shown)}{f' and {more} more' if more > 0 else ''}."


def _count(number: int, thing: str) -> str:
    return f"{number:,} {thing}{'' if number == 1 else 's'}"


def _duration(length: timedelta) -> str:
    hours = length // timedelta(hours=1)
    return _count(hours, "hour") if hours < 48 else _count(hours // 24, "day")
