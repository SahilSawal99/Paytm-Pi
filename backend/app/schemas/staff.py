from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.models.enums import Role

# Only plain letters. Others can look the same, which would let someone pass for a colleague.
_NAME = r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+"
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
EMAIL = rf"^{_NAME}@{_LABEL}(?:\.{_LABEL})+$"


class StaffCreate(BaseModel):
    email: Annotated[
        str,
        StringConstraints(strip_whitespace=True, to_lower=True, max_length=254, pattern=EMAIL),
    ]
    role: Role


class RoleUpdate(BaseModel):
    role: Role


class StaffMember(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    role: Role
    is_active: bool
    # Only while they have a temporary password.
    password_expires_at: datetime | None
    password_expired: bool
    created_at: datetime


class TemporaryPassword(BaseModel):
    """Shown once. Only its hash is stored."""

    email: str
    password: str
    expires_at: datetime
