from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt, UuidPk, one_of
from app.models.enums import AccountVerdict


class Transfer(Base):
    """Money that moved: a payment that was allowed, challenged, or approved after a hold.

    A challenged one is removed again if its extra check ends without the payment going ahead, and
    an approved one if the payment system hears that it can't go ahead after all.

    Accounts are known by the client's own IDs. The same ID is the same account, whether it
    pays or is paid, and an account can be paid without ever having been a customer here.
    """

    __tablename__ = "transfers"
    __table_args__ = (
        CheckConstraint("amount_paise > 0", name="amount_positive"),
        CheckConstraint("payer_ref <> payee_ref", name="two_accounts"),
        # Each includes what the 24-hour totals need, so they read the index alone.
        Index(None, "payee_ref", "moved_at", postgresql_include=["payer_ref", "amount_paise"]),
        Index(None, "payer_ref", "moved_at", postgresql_include=["payee_ref", "amount_paise"]),
        # Whether a customer has paid someone before.
        Index(None, "payer_ref", "payee_ref", "moved_at"),
    )

    decision_id: Mapped[UUID] = mapped_column(ForeignKey("decisions.id"), primary_key=True)
    payer_ref: Mapped[str] = mapped_column(String(100))
    payee_ref: Mapped[str] = mapped_column(String(100))
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    # When the payment was received or, after a hold, when it was approved.
    moved_at: Mapped[datetime]


class AccountReview(Base):
    """A staff verdict on an account. The latest one counts, until it expires."""

    __tablename__ = "account_reviews"
    __table_args__ = (
        CheckConstraint(one_of("verdict", AccountVerdict), name="verdict"),
        # An account that was cleared can turn bad later, so clearing always runs out.
        CheckConstraint("(verdict = 'cleared') = (expires_at IS NOT NULL)", name="expiry"),
        Index(None, "account_ref", "created_at"),
    )

    id: Mapped[UuidPk]
    account_ref: Mapped[str] = mapped_column(String(100))
    verdict: Mapped[str] = mapped_column(String(20))
    note: Mapped[str] = mapped_column(Text)
    reviewed_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    expires_at: Mapped[datetime | None]
    created_at: Mapped[CreatedAt]


class PaymentStop(Base):
    """A customer's payments being stopped, or allowed again. The latest one, by ID, counts."""

    __tablename__ = "payment_stops"
    __table_args__ = (
        CheckConstraint("(api_key_id IS NULL) <> (changed_by IS NULL)", name="one_source"),
        # Otherwise a thief who has the customer's phone could undo the stop.
        CheckConstraint("stopped OR changed_by IS NOT NULL", name="allowed_by_staff"),
        # Says how staff checked that it was really the customer who asked.
        CheckConstraint("stopped = (note IS NULL)", name="note"),
        Index(None, "customer_id", "id"),
    )

    id: Mapped[UuidPk]
    customer_id: Mapped[UUID] = mapped_column(ForeignKey("customers.id"))
    stopped: Mapped[bool]
    # The client whose app asked for it, or the staff member who did it.
    api_key_id: Mapped[UUID | None] = mapped_column(ForeignKey("api_keys.id"))
    changed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str | None] = mapped_column(Text)
    # Not now(), which is when the request started. It may have waited for a payment to finish,
    # and that payment shouldn't look as if it got through after the stop.
    created_at: Mapped[datetime] = mapped_column(server_default=text("clock_timestamp()"))
