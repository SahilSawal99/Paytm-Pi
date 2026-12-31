from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from app.models.enums import AlertKind, SlackStatus
from app.schemas.common import Page


class ManyStopped(BaseModel):
    """Customers in a quarter of an hour, and how that usually is."""

    customers_paying: int
    customers_stopped: int
    usual_customers_paying: int
    usual_customers_stopped: int
    # The rule that stopped the most. It may have another name by now.
    rule_id: UUID
    rule: str


class StoppedAccount(BaseModel):
    account_id: str
    # Empty if the customer did it.
    stopped_by: str | None


class AlertItem(BaseModel):
    id: UUID
    kind: AlertKind
    # As sent to Slack, so without full account IDs.
    message: str
    created_at: datetime
    slack: SlackStatus
    # Only for many stopped payments.
    many_stopped: ManyStopped | None
    # Only for the kill switch: the first few, and how many there are.
    accounts: list[StoppedAccount]
    total_accounts: int


class AlertsResponse(Page[AlertItem]):
    # Whether anything is looking for new alerts.
    running: bool
