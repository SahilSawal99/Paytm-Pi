from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.models.enums import Role

NO_NULL = r"^[^\x00]*$"  # PostgreSQL text cannot hold a null character


Password = Annotated[str, StringConstraints(min_length=1, max_length=256)]


class LoginRequest(BaseModel):
    email: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, to_lower=True, min_length=3, max_length=254, pattern=NO_NULL
        ),
    ]
    password: Password


class PasswordChange(BaseModel):
    current_password: Password
    new_password: Password


class CurrentUserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    role: Role
    # With a temporary password they can do nothing else first.
    must_change_password: bool
