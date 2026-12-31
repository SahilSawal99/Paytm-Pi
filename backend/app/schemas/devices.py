from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.enums import DeviceVerdict
from app.schemas.common import NoteText


class DeviceReviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: DeviceVerdict
    note: NoteText


class DeviceReviewResponse(BaseModel):
    device_id: str
    verdict: DeviceVerdict
    note: str
    reviewed_by: str
    created_at: datetime
    # Only a cleared device has one. After it, the device counts as not reviewed.
    expires_at: datetime | None
