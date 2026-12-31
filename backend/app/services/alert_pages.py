"""What the Alerts page shows."""

from collections import defaultdict
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Alert, Customer, PaymentStop, Rule, RuleChange, User
from app.models.enums import AlertKind, SlackStatus
from app.schemas.alerts import (
    AlertItem,
    AlertsResponse,
    ChangedRule,
    ManyStopped,
    StoppedAccount,
)
from app.schemas.common import PageParams
from app.services.alerts import KEEP_TRYING, PROGRAM
from app.services.programs import is_running
from app.services.rule_changes import STATUS

# How many accounts or rules it lists.
SHOWN_PER_ALERT = 10


async def list_alerts(
    session: AsyncSession, page: PageParams, kind: AlertKind | None
) -> AlertsResponse:
    """Newest first."""
    query = select(Alert, (Alert.created_at > func.now() - KEEP_TRYING).label("recent"))
    if kind:
        query = query.where(Alert.kind == kind)
    total = await session.scalar(query.with_only_columns(func.count(), maintain_column_froms=True))
    rows = (
        await session.execute(
            query.order_by(Alert.created_at.desc(), Alert.id.desc())
            .offset(page.offset)
            .limit(page.page_size)
        )
    ).all()
    alerts = [alert for alert, _ in rows]
    accounts = await _stopped_accounts(session, alerts)
    changes = await _changed_rules(session, alerts)
    return AlertsResponse(
        items=[
            AlertItem(
                id=alert.id,
                kind=AlertKind(alert.kind),
                message=alert.message,
                created_at=alert.created_at,
                slack=_slack_status(alert, recent),
                many_stopped=ManyStopped(**alert.details)
                if alert.kind == AlertKind.MANY_STOPPED
                else None,
                accounts=accounts[alert.id],
                total_accounts=len(alert.details.get("stop_ids", [])),
                rule_changes=changes[alert.id],
                total_rule_changes=len(alert.details.get("change_ids", [])),
            )
            for alert, recent in rows
        ],
        total=total or 0,
        page=page.page,
        page_size=page.page_size,
        running=await is_running(session, PROGRAM),
    )


def _slack_status(alert: Alert, recent: bool) -> SlackStatus:
    if alert.sent_at:
        return SlackStatus.SENT
    return SlackStatus.WAITING if recent else SlackStatus.NOT_SENT


def _first_few(alerts: list[Alert], ids: str) -> dict[UUID, UUID]:
    """What each alert is about, and the alert's own ID. So one query is enough for the page."""
    return {
        UUID(row_id): alert.id
        for alert in alerts
        for row_id in alert.details.get(ids, [])[:SHOWN_PER_ALERT]
    }


async def _stopped_accounts(
    session: AsyncSession, alerts: list[Alert]
) -> defaultdict[UUID, list[StoppedAccount]]:
    alert_of = _first_few(alerts, "stop_ids")
    accounts: defaultdict[UUID, list[StoppedAccount]] = defaultdict(list)
    if alert_of:
        stops = await session.execute(
            select(PaymentStop.id, Customer.external_ref, User.email)
            .join(Customer, Customer.id == PaymentStop.customer_id)
            .outerjoin(User, User.id == PaymentStop.changed_by)
            .where(PaymentStop.id.in_(alert_of))
            .order_by(PaymentStop.id)
        )
        for stop_id, account_id, email in stops:
            accounts[alert_of[stop_id]].append(
                StoppedAccount(account_id=account_id, stopped_by=email)
            )
    return accounts


async def _changed_rules(
    session: AsyncSession, alerts: list[Alert]
) -> defaultdict[UUID, list[ChangedRule]]:
    alert_of = _first_few(alerts, "change_ids")
    rules: defaultdict[UUID, list[ChangedRule]] = defaultdict(list)
    if alert_of:
        changes = await session.execute(
            select(RuleChange.id, Rule.id, Rule.name, User.email, STATUS)
            .join(Rule, Rule.id == RuleChange.rule_id)
            .join(User, User.id == RuleChange.asked_by)
            .where(RuleChange.id.in_(alert_of))
            .order_by(RuleChange.id)
        )
        for change_id, rule_id, rule, email, status in changes:
            rules[alert_of[change_id]].append(
                ChangedRule(rule_id=rule_id, rule=rule, asked_by=email, status=status)
            )
    return rules
