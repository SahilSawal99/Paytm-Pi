from datetime import datetime
from enum import StrEnum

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


class DeviceFilter(StrEnum):
    SUSPECT = "suspect"  # marked as used for fraud, or recent fraud that nobody has reviewed
    UNREVIEWED = "unreviewed"  # only the recent fraud
    FRAUD = "fraud"
    CLEARED = "cleared"
    ALL = "all"


class DeviceSummary(BaseModel):
    device_id: str
    # Empty when nobody has reviewed the device, or a clearing has expired.
    verdict: DeviceVerdict | None
    customers: int
    # How many of them had a payment from it that turned out to be fraud. Counted by payment time.
    customers_with_fraud_30d: int
    first_used_at: datetime
    last_used_at: datetime


class DeviceCustomer(BaseModel):
    customer_id: str
    first_used_at: datetime
    last_used_at: datetime
    # From this device, since the beginning.
    payments: int
    fraud_payments: int


class DeviceDetail(DeviceSummary):
    # First used it more than 30 days ago, so it may be their own phone.
    long_time_customers: int
    # At most 50, those with the most fraud first.
    used_by: list[DeviceCustomer]
    # Newest first.
    reviews: list[DeviceReviewResponse]
