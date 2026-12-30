from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt, UuidPk, one_of
from app.models.enums import AccountVerdict


class Transfer(Base):
    """Money that moved: a payment that was allowed, challenged, or approved after a hold.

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
