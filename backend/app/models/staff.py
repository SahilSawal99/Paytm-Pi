from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, String, true
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt, UuidPk, one_of
from app.models.enums import Role


class User(Base):
    """A staff member who signs in to the dashboard."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(one_of("role", Role), name="role"),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
    )

    id: Mapped[UuidPk]
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20))
    # Only for a temporary password, which its owner has to replace. Their own never expires.
    password_expires_at: Mapped[datetime | None]
    is_active: Mapped[bool] = mapped_column(server_default=true())
    created_at: Mapped[CreatedAt]

    @property
    def must_change_password(self) -> bool:
        return self.password_expires_at is not None

    @property
    def password_expired(self) -> bool:
        """They didn't choose their own in time, so they need another temporary one."""
        until = self.password_expires_at
        return until is not None and until <= datetime.now(UTC)


class StaffSession(Base):
    """One sign-in. Signing out deletes it, which ends that session everywhere at once."""

    __tablename__ = "staff_sessions"

    id: Mapped[UuidPk]
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    expires_at: Mapped[datetime]
    created_at: Mapped[CreatedAt]


class ApiKey(Base):
    """A key used by a client system. Only its SHA-256 hash is stored."""

    __tablename__ = "api_keys"
    __table_args__ = (
        CheckConstraint("(old_key_hash IS NULL) = (old_key_until IS NULL)", name="old_key"),
    )

    id: Mapped[UuidPk]
    name: Mapped[str] = mapped_column(String(100), unique=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # The key before it was replaced, which may keep working for a while.
    old_key_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    old_key_until: Mapped[datetime | None]
    is_active: Mapped[bool] = mapped_column(server_default=true())
    created_at: Mapped[CreatedAt]

    @property
    def version(self) -> str:
        """Another one after each new key. Says nothing about the key itself."""
        return self.key_hash[:12]

    @property
    def old_key_works_until(self) -> datetime | None:
        until = self.old_key_until
        return until if self.is_active and until and until > datetime.now(UTC) else None
