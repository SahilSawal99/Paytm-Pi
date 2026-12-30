from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.models.enums import Role

NO_NULL = r"^[^\x00]*$"  # PostgreSQL text cannot hold a null character


class LoginRequest(BaseModel):
    email: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, to_lower=True, min_length=3, max_length=254, pattern=NO_NULL
        ),
    ]
    password: Annotated[str, StringConstraints(min_length=1, max_length=256)]


class CurrentUserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    role: Role
