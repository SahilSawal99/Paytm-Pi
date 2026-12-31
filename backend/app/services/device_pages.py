"""What the Devices pages show. Deciding on payments uses services/devices.py instead."""

from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Integer,
    Select,
    Subquery,
    and_,
    cast,
    desc,
    func,
    literal,
    null,
    or_,
    select,
    true,
    union_all,
)
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Customer,
    CustomerDevice,
    Decision,
    Device,
    DeviceReview,
    Event,
    PaymentReview,
    User,
)
from app.models.enums import DeviceVerdict, EventType
from app.schemas.common import Page, PageParams
from app.schemas.devices import (
    DeviceCustomer,
    DeviceDetail,
    DeviceFilter,
    DeviceReviewResponse,
    DeviceSummary,
)
from app.services.devices import RECENT, current_verdict, customers_with_fraud, find_device
from app.services.verdicts import marked_as_fraud

# A customer who has used a device for longer than this may well own it.
LONG_TIME = timedelta(days=30)
# How many customers a device's own page can show.
MOST_CUSTOMERS = 50


async def list_devices(
    session: AsyncSession, page: PageParams, *, show: DeviceFilter, starts_with: str | None
) -> Page[DeviceSummary]:
    """Devices with fraud against the most customers come first, then the newest ones."""
    found = _devices(show)
    if starts_with:
        found = found.where(Device.external_ref.startswith(starts_with, autoescape=True))
    total = await session.scalar(select(func.count()).select_from(found.subquery()))
    # Only what decides the order is worked out for all of them. IDs are in order of time.
    order = found.selected_columns
    shown = (
        found.order_by(order.with_fraud.desc(), order.id.desc())
        .offset(page.offset)
        .limit(page.page_size)
        .subquery()
    )
    used = _used(shown.c.id).lateral()
    rows = await session.execute(
        select(shown, used)
        .join(used, true())
        .order_by(shown.c.with_fraud.desc(), shown.c.id.desc())
    )
    return Page(
        items=[_summary(row) for row in rows],
        total=total or 0,
        page=page.page,
        page_size=page.page_size,
    )


async def get_device(session: AsyncSession, device_ref: str) -> DeviceDetail:
    device_id = await find_device(session, device_ref)
    with_fraud = _with_recent_fraud().where(PaymentReview.device_id == device_id)
    device = (
        await session.execute(
            select(
                literal(device_ref).label("ref"),
                with_fraud.scalar_subquery().label("with_fraud"),
                current_verdict(device_id).scalar_subquery().label("verdict"),
                _used(device_id).subquery(),
            )
        )
    ).one()
    reviews = await session.execute(
        select(DeviceReview, User.email)
        .join(User, User.id == DeviceReview.reviewed_by)
        .where(DeviceReview.device_id == device_id)
        .order_by(DeviceReview.created_at.desc(), DeviceReview.id.desc())
    )
    return DeviceDetail(
        **_summary(device).model_dump(),
        long_time_customers=device.long_time_customers,
        used_by=await _used_by(session, device_id),
        reviews=[
            DeviceReviewResponse(
                device_id=device_ref,
                verdict=review.verdict,
                note=review.note,
                reviewed_by=email,
                created_at=review.created_at,
                expires_at=review.expires_at,
            )
            for review, email in reviews
        ],
    )


async def _used_by(session: AsyncSession, device_id: UUID) -> list[DeviceCustomer]:
    """Those with the most fraud first, then those who used it last."""
    # Added up from one long list. Joining customers to their payments instead takes seconds for a
    # device that thousands of people use, because PostgreSQL expects only a few.
    uses = union_all(
        select(
            CustomerDevice.customer_id,
            CustomerDevice.first_seen_at,
            CustomerDevice.last_seen_at,
            literal(0).label("payment"),
            literal(0).label("fraud"),
        ).where(CustomerDevice.device_id == device_id),
        select(Event.customer_id, null(), null(), 1, cast(marked_as_fraud(Decision.id), Integer))
        .join(Decision, Decision.event_id == Event.id)
        .where(Event.device_id == device_id, Event.type == EventType.PAYMENT),
    ).subquery()
    used = (
        select(
            uses.c.customer_id,
            func.max(uses.c.first_seen_at).label("first_used_at"),
            func.max(uses.c.last_seen_at).label("last_used_at"),
            func.sum(uses.c.payment).label("payments"),
            func.sum(uses.c.fraud).label("fraud"),
        )
        .group_by(uses.c.customer_id)
        .order_by(desc("fraud"), desc("last_used_at"), uses.c.customer_id)
        .limit(MOST_CUSTOMERS)
        .subquery()
    )
    rows = await session.execute(
        select(Customer.external_ref, used)
        .join(used, used.c.customer_id == Customer.id)
        .order_by(used.c.fraud.desc(), used.c.last_used_at.desc(), used.c.customer_id)
    )
    return [
        DeviceCustomer(
            customer_id=row.external_ref,
            first_used_at=row.first_used_at,
            last_used_at=row.last_used_at,
            payments=row.payments,
            fraud_payments=row.fraud,
        )
        for row in rows
    ]


def _used(device_id: Any) -> Select[*tuple[Any, ...]]:
    """How many customers used a device, and when."""
    return select(
        func.count().label("customers"),
        func.count()
        .filter(CustomerDevice.first_seen_at < func.now() - LONG_TIME)
        .label("long_time_customers"),
        func.min(CustomerDevice.first_seen_at).label("first_used_at"),
        func.max(CustomerDevice.last_seen_at).label("last_used_at"),
    ).where(CustomerDevice.device_id == device_id)


def _with_recent_fraud() -> Select[int]:
    return customers_with_fraud(func.now() - RECENT)


def _devices(show: DeviceFilter) -> Select[*tuple[Any, ...]]:
    """The devices to list, each with its verdict and how many customers had fraud lately."""
    recent = (
        _with_recent_fraud()
        .with_only_columns(
            PaymentReview.device_id,
            func.count(Event.customer_id.distinct()).label("customers"),
            maintain_column_froms=True,
        )
        .group_by(PaymentReview.device_id)
        .subquery()
    )
    verdicts = _current_verdicts()
    devices = (
        select(
            Device.id,
            Device.external_ref.label("ref"),
            func.coalesce(recent.c.customers, 0).label("with_fraud"),
            verdicts.c.verdict,
        )
        .outerjoin(recent, recent.c.device_id == Device.id)
        .outerjoin(verdicts, verdicts.c.device_id == Device.id)
    )
    unreviewed = and_(recent.c.customers > 0, verdicts.c.verdict.is_(None))
    if show == DeviceFilter.SUSPECT:
        return devices.where(or_(verdicts.c.verdict == DeviceVerdict.FRAUD, unreviewed))
    if show == DeviceFilter.UNREVIEWED:
        return devices.where(unreviewed)
    if show == DeviceFilter.ALL:
        return devices
    return devices.where(verdicts.c.verdict == DeviceVerdict(show))


def _current_verdicts() -> Subquery:
    """Every device's latest verdict, leaving out those that have expired."""
    latest = (
        select(DeviceReview.device_id, DeviceReview.verdict, DeviceReview.expires_at)
        .ext(distinct_on(DeviceReview.device_id))
        .order_by(DeviceReview.device_id, DeviceReview.created_at.desc(), DeviceReview.id.desc())
        .subquery()
    )
    return (
        select(latest.c.device_id, latest.c.verdict)
        .where(or_(latest.c.expires_at.is_(None), latest.c.expires_at > func.now()))
        .subquery()
    )


def _summary(row: Any) -> DeviceSummary:
    return DeviceSummary(
        device_id=row.ref,
        verdict=row.verdict,
        customers=row.customers,
        customers_with_fraud_30d=row.with_fraud,
        first_used_at=row.first_used_at,
        last_used_at=row.last_used_at,
    )
