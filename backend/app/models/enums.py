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


class RuleChangeStatus(StrEnum):
    """A change that another admin has to approve."""

    WAITING = "waiting"  # the rule is still as it was
    UNAPPROVED = "unapproved"  # it counts already, but no other admin has looked at it
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"  # by the person who asked
    OUTDATED = "outdated"  # the rule was changed in the meantime
    LEFT = "left"  # the person who asked is no longer an admin
    EXPIRED = "expired"  # nobody decided in time


class AlertKind(StrEnum):
    MANY_STOPPED = "many_stopped"
    KILL_SWITCH = "kill_switch"
    CASES_WAITING = "cases_waiting"
    RULE_WAITING = "rule_waiting"
    RULE_APPLIED = "rule_applied"  # without approval


class SlackStatus(StrEnum):
    SENT = "sent"
    WAITING = "waiting"  # still trying
    NOT_SENT = "not_sent"  # gave up, or Slack isn't set up


class SummaryProblem(StrEnum):
    """Why there is no summary, although someone asked for one."""

    NOTHING_OPEN = "nothing_open"  # staff decided on the last payment in the meantime
    PRIVATE_DATA = "private_data"  # an ID was in the text, so nothing was sent
    LIMIT_REACHED = "limit_reached"  # no more requests today
    KEY_REFUSED = "key_refused"
    REQUEST_REFUSED = "request_refused"  # such as when the credit is used up
    UNREACHABLE = "unreachable"  # or too busy
    DECLINED = "declined"  # Claude didn't want to write it
    CHECK_FAILED = "check_failed"  # it had a number that isn't in the facts, or gave advice
    TOO_LATE = "too_late"  # the program stopped


class ReviewSource(StrEnum):
    CLIENT = "client"  # reported through the API
    STAFF = "staff"
    CASE = "case"  # staff approved or rejected its case
