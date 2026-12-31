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
    SENDERS_24H = "senders_24h"
    RECEIVED_24H_PAISE = "received_24h_paise"
    PASSED_ON_PERCENT_24H = "passed_on_percent_24h"
    PAYER_CLEARED = "payer_cleared"
    CONFIRMED_MULE = "confirmed_mule"
    NEW_PAYEE = "new_payee"
    SENT_TO_NEW_PAYEES_24H_PAISE = "sent_to_new_payees_24h_paise"
    TIMES_LARGEST_PAYMENT_90D = "times_largest_payment_90d"
    EARLIER_PAYMENTS_90D = "earlier_payments_90d"
    CHECKS_NOT_PASSED_24H = "checks_not_passed_24h"
    FRAUD_DEVICE = "fraud_device"
    OTHERS_WITH_FRAUD_ON_DEVICE_30D = "others_with_fraud_on_device_30d"


# Yes or no facts are 1 or 0.
Unit = Literal["paise", "hours", "count", "percent", "times", "yes_no"]
Number = int | float
# Holds every fact available for the event's type, and no others.
Facts = dict[FieldName, Number]


@dataclass(frozen=True)
class RuleField:
    label: str
    unit: Unit
    describe: Callable[[Number], str]
    event_types: frozenset[EventType] = frozenset(EventType)

    @property
    def whole_numbers(self) -> bool:
        return self.unit not in ("hours", "percent", "times")


PAYMENTS_ONLY = frozenset({EventType.PAYMENT})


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
        event_types=PAYMENTS_ONLY,
    ),
    FieldName.DEVICE_AGE_HOURS: RuleField(
        label="Device age for this customer",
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
    FieldName.SENDERS_24H: RuleField(
        label="People who paid this customer in the last 24 hours",
        unit="count",
        describe=lambda value: (
            f"paid by {value} {'person' if value == 1 else 'people'} in 24 hours"
        ),
        event_types=PAYMENTS_ONLY,
    ),
    FieldName.RECEIVED_24H_PAISE: RuleField(
        label="Money this customer received in the last 24 hours",
        unit="paise",
        describe=lambda value: f"received {format_rupees(int(value))} in 24 hours",
        event_types=PAYMENTS_ONLY,
    ),
    FieldName.PASSED_ON_PERCENT_24H: RuleField(
        label="Share of received money passed on in the last 24 hours",
        unit="percent",
        describe=lambda value: f"passed on {value:g}% of money received in 24 hours",
        event_types=PAYMENTS_ONLY,
    ),
    FieldName.PAYER_CLEARED: RuleField(
        label="Customer cleared by staff",
        unit="yes_no",
        describe=lambda value: "cleared by staff" if value else "not cleared by staff",
        event_types=PAYMENTS_ONLY,
    ),
    FieldName.CONFIRMED_MULE: RuleField(
        label="Payer or payee is a confirmed mule",
        unit="yes_no",
        describe=lambda value: (
            "payer or payee is a confirmed mule" if value else "no confirmed mule involved"
        ),
        event_types=PAYMENTS_ONLY,
    ),
    FieldName.NEW_PAYEE: RuleField(
        label="Payee is new to this customer",
        unit="yes_no",
        describe=lambda value: "new payee" if value else "payee the customer has paid before",
        event_types=PAYMENTS_ONLY,
    ),
    FieldName.SENT_TO_NEW_PAYEES_24H_PAISE: RuleField(
        label="Sent to new payees in the last 24 hours",
        unit="paise",
        describe=lambda value: f"{format_rupees(int(value))} sent to new payees in 24 hours",
        event_types=PAYMENTS_ONLY,
    ),
    FieldName.TIMES_LARGEST_PAYMENT_90D: RuleField(
        label="Sent to new payees, compared with largest payment",
        unit="times",
        describe=lambda value: (
            f"{f'{value:,.1f}'.removesuffix('.0')} times the customer's largest payment in 90 days"
        ),
        event_types=PAYMENTS_ONLY,
    ),
    FieldName.EARLIER_PAYMENTS_90D: RuleField(
        label="Customer's payments in 90 days, before the last 24 hours",
        unit="count",
        describe=lambda value: f"{_plural(value, 'earlier payment')} in 90 days",
        event_types=PAYMENTS_ONLY,
    ),
    FieldName.CHECKS_NOT_PASSED_24H: RuleField(
        label="Customer's extra checks not passed in the last 24 hours",
        unit="count",
        describe=lambda value: f"{_plural(value, 'extra check')} not passed in 24 hours",
        event_types=PAYMENTS_ONLY,
    ),
    FieldName.FRAUD_DEVICE: RuleField(
        label="Device marked as used for fraud",
        unit="yes_no",
        describe=lambda value: (
            "device marked as used for fraud" if value else "device not marked as used for fraud"
        ),
        event_types=PAYMENTS_ONLY,
    ),
    FieldName.OTHERS_WITH_FRAUD_ON_DEVICE_30D: RuleField(
        label="Other customers with fraud on this device in the last 30 days",
        unit="count",
        describe=lambda value: (
            f"fraud against {_plural(value, 'other customer')} from this device in 30 days"
        ),
        event_types=PAYMENTS_ONLY,
    ),
}
