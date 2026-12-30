"""The facts a rule may test. Anything not listed here is rejected."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from app.core.money import format_rupees
from app.models.enums import EventType


class FieldName(StrEnum):
    AMOUNT_PAISE = "amount_paise"
    DEVICE_AGE_HOURS = "device_age_hours"
    PAYMENTS_10M = "payments_10m"
    FAILED_LOGINS_30M = "failed_logins_30m"
    ACCOUNTS_ON_DEVICE_24H = "accounts_on_device_24h"


Number = int | float
# amount_paise is present for payments only. Every other fact is always present.
Facts = dict[FieldName, Number]


@dataclass(frozen=True)
class RuleField:
    label: str
    unit: Literal["paise", "hours", "count"]
    describe: Callable[[Number], str]
    event_types: frozenset[EventType] = frozenset(EventType)


def _describe_device_age(hours: Number) -> str:
    if hours < 1:
        return "device first used less than an hour ago"
    if hours < 48:
        return f"device first used {_plural(int(hours), 'hour')} ago"
    return f"device first used {_plural(int(hours // 24), 'day')} ago"


def _plural(count: Number, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


RULE_FIELDS: dict[FieldName, RuleField] = {
    FieldName.AMOUNT_PAISE: RuleField(
        label="Payment amount",
        unit="paise",
        describe=lambda value: f"amount {format_rupees(int(value))}",
        event_types=frozenset({EventType.PAYMENT}),
    ),
    FieldName.DEVICE_AGE_HOURS: RuleField(
        label="Hours since this customer first used the device",
        unit="hours",
        describe=_describe_device_age,
    ),
    FieldName.PAYMENTS_10M: RuleField(
        label="Customer's payments in the last 10 minutes",
        unit="count",
        describe=lambda value: f"{_plural(value, 'payment')} in 10 minutes",
    ),
    FieldName.FAILED_LOGINS_30M: RuleField(
        label="Customer's failed logins in the last 30 minutes",
        unit="count",
        describe=lambda value: f"{_plural(value, 'failed login')} in 30 minutes",
    ),
    FieldName.ACCOUNTS_ON_DEVICE_24H: RuleField(
        label="Accounts on this device in the last 24 hours",
        unit="count",
        describe=lambda value: f"{_plural(value, 'account')} on this device in 24 hours",
    ),
}
