import type {
  AccountVerdict,
  CaseStatus,
  EventType,
  Operator,
  Outcome,
  PaymentVerdict,
  RuleCategory,
} from "./types";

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
};

export const ACCOUNT_VERDICTS: Record<AccountVerdict, string> = {
  mule: "Confirmed mule",
  cleared: "Cleared",
};

export const PAYMENT_VERDICTS: Record<PaymentVerdict, string> = {
  fraud: "Fraud",
  genuine: "Genuine",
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
