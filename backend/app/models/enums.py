from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    ANALYST = "analyst"


class EventType(StrEnum):
    PAYMENT = "payment"
    LOGIN = "login"
    SIGNUP = "signup"
    PROMO = "promo"


class Outcome(StrEnum):
    ALLOW = "allow"
    CHALLENGE = "challenge"
    HOLD = "hold"
    BLOCK = "block"


class CheckResult(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    NO_ANSWER = "no_answer"


class RuleCategory(StrEnum):
    ACCOUNT_TAKEOVER = "account_takeover"
    PROMO_ABUSE = "promo_abuse"
    TRANSACTION_FRAUD = "transaction_fraud"
    MULE_ACCOUNT = "mule_account"


class CaseStatus(StrEnum):
    OPEN = "open"
    APPROVED = "approved"
    REJECTED = "rejected"
    # Nobody decided in time. Worked out and never saved: see case_status.py.
    EXPIRED = "expired"


class StaffDecision(StrEnum):
    """What the payment system hears about a payment that it holds."""

    WAITING = "waiting"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class TakenBy(StrEnum):
    """For finding open cases."""

    ME = "me"
    NOBODY = "nobody"


class AccountVerdict(StrEnum):
    MULE = "mule"
    CLEARED = "cleared"


class DeviceVerdict(StrEnum):
    FRAUD = "fraud"
    CLEARED = "cleared"


class PaymentVerdict(StrEnum):
    FRAUD = "fraud"
    GENUINE = "genuine"


class AlertKind(StrEnum):
    MANY_STOPPED = "many_stopped"
    KILL_SWITCH = "kill_switch"
    CASES_WAITING = "cases_waiting"


class SlackStatus(StrEnum):
    SENT = "sent"
    WAITING = "waiting"  # still trying
    NOT_SENT = "not_sent"  # gave up, or Slack isn't set up


class ReviewSource(StrEnum):
    CLIENT = "client"  # reported through the API
    STAFF = "staff"
    CASE = "case"  # staff approved or rejected its case
