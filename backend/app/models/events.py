from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt, UuidPk, one_of
from app.models.enums import DeviceVerdict, EventType


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[UuidPk]
    external_ref: Mapped[str] = mapped_column(String(100), unique=True)
    created_at: Mapped[CreatedAt]
    # When they last passed an extra check, or staff last approved a payment of theirs. Checks
    # they didn't pass before that no longer count against them.
    checks_cleared_at: Mapped[datetime | None]


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[UuidPk]
    external_ref: Mapped[str] = mapped_column(String(100), unique=True)
    first_seen_at: Mapped[CreatedAt]


class CustomerDevice(Base):
    """When a customer first used a device. Tells us whether the device is new to them."""

    __tablename__ = "customer_devices"

    customer_id: Mapped[UUID] = mapped_column(ForeignKey("customers.id"), primary_key=True)
    device_id: Mapped[UUID] = mapped_column(ForeignKey("devices.id"), primary_key=True, index=True)
    first_seen_at: Mapped[CreatedAt]
    last_seen_at: Mapped[CreatedAt]


class DeviceReview(Base):
    """A staff verdict on a device. The latest one counts, until it expires."""

    __tablename__ = "device_reviews"
    __table_args__ = (
        CheckConstraint(one_of("verdict", DeviceVerdict), name="verdict"),
        # A device that was cleared can be stolen later, so clearing always runs out.
        CheckConstraint("(verdict = 'cleared') = (expires_at IS NOT NULL)", name="expiry"),
        Index(None, "device_id", "created_at"),
    )

    id: Mapped[UuidPk]
    device_id: Mapped[UUID] = mapped_column(ForeignKey("devices.id"))
    verdict: Mapped[str] = mapped_column(String(20))
    note: Mapped[str] = mapped_column(Text)
    reviewed_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    expires_at: Mapped[datetime | None]
    created_at: Mapped[CreatedAt]


class Event(Base):
    """One request to POST /v1/decisions."""

    __tablename__ = "events"
    __table_args__ = (
        UniqueConstraint("api_key_id", "idempotency_key"),
        CheckConstraint(one_of("type", EventType), name="type"),
        CheckConstraint("amount_paise > 0", name="amount_positive"),
        CheckConstraint(
            "(type = 'payment') = (amount_paise IS NOT NULL)"
            " AND (type = 'payment') = (payee_ref IS NOT NULL)",
            name="payment_fields",
        ),
        CheckConstraint("(type = 'login') = (login_success IS NOT NULL)", name="login_fields"),
        CheckConstraint("(type = 'promo') = (promo_code IS NOT NULL)", name="promo_fields"),
        # These serve the counters when Redis is unavailable.
        Index(None, "customer_id", "type", "received_at"),
        Index(None, "device_id", "type", "received_at"),
        Index(None, "received_at"),
        # Finds accounts that have only ever been paid.
        Index(None, "payee_ref", postgresql_where=text("payee_ref IS NOT NULL")),
    )

    id: Mapped[UuidPk]
    api_key_id: Mapped[UUID] = mapped_column(ForeignKey("api_keys.id"))
    idempotency_key: Mapped[str] = mapped_column(String(255))
    request_hash: Mapped[str] = mapped_column(String(64))
    type: Mapped[str] = mapped_column(String(20))
    customer_id: Mapped[UUID] = mapped_column(ForeignKey("customers.id"))
    device_id: Mapped[UUID] = mapped_column(ForeignKey("devices.id"))
    amount_paise: Mapped[int | None] = mapped_column(BigInteger)
    payee_ref: Mapped[str | None] = mapped_column(String(100))
    promo_code: Mapped[str | None] = mapped_column(String(50))
    login_success: Mapped[bool | None]
    ip: Mapped[str | None] = mapped_column(INET)
    # occurred_at is what the client reported. Counters use received_at, set by the server.
    occurred_at: Mapped[datetime]
    received_at: Mapped[CreatedAt]
