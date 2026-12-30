from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.enums import AccountVerdict
from app.schemas.common import NoteText


class AccountReviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: AccountVerdict
    note: NoteText


class AccountReviewResponse(BaseModel):
    account_id: str
    verdict: AccountVerdict
    note: str
    reviewed_by: str
    created_at: datetime
    # Only a cleared account has one. After it, the account counts as not reviewed.
    expires_at: datetime | None
