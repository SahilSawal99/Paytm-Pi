import type {
  AccountVerdict,
  AlertKind,
  CaseStatus,
  CheckResult,
  DeviceVerdict,
  EventType,
  Operator,
  Outcome,
  PaymentVerdict,
  Role,
  RuleCategory,
  RuleChangeStatus,
  SlackStatus,
} from "./types";

export const ROLES: Record<Role, string> = {
  analyst: "Analyst",
  admin: "Admin",
};

export const EVENT_TYPES: Record<EventType, string> = {
  payment: "Payment",
  login: "Login",
  signup: "Signup",
  promo: "Promo",
};

export const OUTCOMES: Record<Outcome, string> = {
  allow: "Allow",
  challenge: "Challenge",
  hold: "Hold",
  block: "Block",
};

export const CASE_STATUSES: Record<CaseStatus, string> = {
  open: "Open",
  approved: "Approved",
  rejected: "Rejected",
  expired: "Expired",
};

export const ACCOUNT_VERDICTS: Record<AccountVerdict, string> = {
  mule: "Confirmed mule",
  cleared: "Cleared",
};

export const DEVICE_VERDICTS: Record<DeviceVerdict, string> = {
  fraud: "Used for fraud",
  cleared: "Cleared",
};

export const PAYMENT_VERDICTS: Record<PaymentVerdict, string> = {
  fraud: "Fraud",
  genuine: "Genuine",
};

export const CHECK_RESULTS: Record<CheckResult, string> = {
  passed: "Passed",
  failed: "Failed",
  no_answer: "No answer",
};

/** What came of an extra check. Every challenged payment is in one of these. */
export const CHECK_ENDS = {
  passed: "Passed",
  not_passed: "Failed or no answer",
  customer_stopped: "Stopped by the customer",
  no_result: "No result",
};

export const ALERT_KINDS: Record<AlertKind, string> = {
  many_stopped: "Many payments stopped",
  kill_switch: "Kill switch used",
  cases_waiting: "Cases waiting",
  rule_waiting: "Rule change waiting",
  rule_applied: "Rule changed without approval",
};

/** What became of a change to a rule. */
export const RULE_CHANGE_STATUSES: Record<RuleChangeStatus, string> = {
  waiting: "still waiting",
  unapproved: "not approved yet",
  approved: "approved",
  rejected: "rejected",
  withdrawn: "withdrawn",
  outdated: "ended, because the rule was changed in the meantime",
  left: "ended, because they are no longer an admin",
  expired: "ended, because nobody decided within 7 days",
};

export const SLACK_STATUSES: Record<SlackStatus, string> = {
  sent: "Sent",
  waiting: "Waiting to be sent",
  not_sent: "Not sent",
};

export const RULE_CATEGORIES: Record<RuleCategory, string> = {
  account_takeover: "Account takeover",
  promo_abuse: "Promo abuse",
  transaction_fraud: "Transaction fraud",
  mule_account: "Mule account",
};

export const OPERATORS: Record<Operator, string> = {
  lt: "less than",
  lte: "at most",
  gt: "more than",
  gte: "at least",
  eq: "exactly",
  ne: "not",
};

export const TIME_RANGES = {
  "24h": "Last 24 hours",
  "7d": "Last 7 days",
  "30d": "Last 30 days",
  all: "All time",
};
