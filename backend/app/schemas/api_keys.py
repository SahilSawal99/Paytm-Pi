from datetime import datetime
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints


class OldKeyStops(StrEnum):
    NOW = "now"
    IN_24_HOURS = "in_24_hours"


class ApiKeyCreate(BaseModel):
    name: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1F\x7F]*$"
        ),
    ]


class ApiKeyReplace(BaseModel):
    # Of the key to replace. Refused if someone else has replaced it since.
    version: Annotated[str, StringConstraints(max_length=100)]
    old_key_stops: OldKeyStops


class ApiKeySummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    is_active: bool
    version: str
    # Only while the key from before still works.
    old_key_works_until: datetime | None
    created_at: datetime


class NewApiKey(BaseModel):
    """Shown once. Only its hash is stored."""

    name: str
    key: str
    old_key_works_until: datetime | None
