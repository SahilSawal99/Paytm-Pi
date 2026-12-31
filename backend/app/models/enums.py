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


class AccountVerdict(StrEnum):
    MULE = "mule"
    CLEARED = "cleared"


class PaymentVerdict(StrEnum):
    FRAUD = "fraud"
    GENUINE = "genuine"


class AlertKind(StrEnum):
    MANY_STOPPED = "many_stopped"
    KILL_SWITCH = "kill_switch"
    CASES_WAITING = "cases_waiting"


class ReviewSource(StrEnum):
    CLIENT = "client"  # reported through the API
    STAFF = "staff"
    CASE = "case"  # staff approved or rejected its case
