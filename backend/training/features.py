"""What the model looks at: facts that rules can test too. Never who the customer or payee is."""

from collections.abc import Mapping
from enum import IntEnum

from app.rules.fields import FieldName, Number


class Direction(IntEnum):
    """Whether more of something may only raise the score, only lower it, or do either.

    Without this, a model can learn from chance that ten failed logins are safer than nine.
    """

    RAISES = 1
    EITHER = 0
    LOWERS = -1


# In the order the model gets them. Three facts are left out. Staff verdicts on accounts and the
# number of failed checks are made up in the training data, so they would teach it nothing real.
FEATURES = {
    FieldName.AMOUNT_PAISE: Direction.RAISES,
    FieldName.DEVICE_AGE_HOURS: Direction.LOWERS,
    FieldName.PAYMENTS_10M: Direction.RAISES,
    FieldName.FAILED_LOGINS_30M: Direction.RAISES,
    FieldName.ACCOUNTS_ON_DEVICE_24H: Direction.RAISES,
    FieldName.SENDERS_24H: Direction.EITHER,
    FieldName.RECEIVED_24H_PAISE: Direction.EITHER,
    FieldName.PASSED_ON_PERCENT_24H: Direction.RAISES,
    FieldName.NEW_PAYEE: Direction.RAISES,
    FieldName.SENT_TO_NEW_PAYEES_24H_PAISE: Direction.RAISES,
    FieldName.TIMES_LARGEST_PAYMENT_90D: Direction.RAISES,
    FieldName.EARLIER_PAYMENTS_90D: Direction.EITHER,
}


def features(facts: Mapping[str, Number]) -> list[float]:
    """Raises KeyError if a fact is missing, which means the payment is from before it existed."""
    return [float(facts[name]) for name in FEATURES]
