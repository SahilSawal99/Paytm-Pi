"""What the Alerts page shows."""

from collections import defaultdict
from uuid import UUID

from sqlalchemy import column, exists, func, select, table
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Alert, Customer, PaymentStop, User
from app.models.enums import AlertKind, SlackStatus
from app.schemas.alerts import AlertItem, AlertsResponse, ManyStopped, StoppedAccount
from app.schemas.common import PageParams
from app.services.alerts import KEEP_TRYING, PROGRAM

ACCOUNTS_PER_ALERT = 10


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
    accounts = await _stopped_accounts(session, [alert for alert, _ in rows])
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
            )
            for alert, recent in rows
        ],
        total=total or 0,
        page=page.page,
        page_size=page.page_size,
        running=await _is_running(session),
    )


def _slack_status(alert: Alert, recent: bool) -> SlackStatus:
    if alert.sent_at:
        return SlackStatus.SENT
    return SlackStatus.WAITING if recent else SlackStatus.NOT_SENT


async def _stopped_accounts(
    session: AsyncSession, alerts: list[Alert]
) -> defaultdict[UUID, list[StoppedAccount]]:
    """The first few of each alert, in one query for the whole page."""
    alert_of = {
        UUID(stop_id): alert.id
        for alert in alerts
        for stop_id in alert.details.get("stop_ids", [])[:ACCOUNTS_PER_ALERT]
    }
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


async def _is_running(session: AsyncSession) -> bool:
    """Whether the program that looks for alerts has this database open. It keeps it open for as
    long as it runs, so nothing has to be saved every minute only to know this.
    """
    connected = table("pg_stat_activity", column("datname"), column("application_name"))
    query = select(
        exists().where(
            connected.c.datname == func.current_database(),
            connected.c.application_name == PROGRAM,
        )
    )
    return bool(await session.scalar(query))
