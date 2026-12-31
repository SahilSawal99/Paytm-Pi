/** Shapes returned by the API. Money is always whole paise, times are always UTC. */

export type Role = "admin" | "analyst";
export type EventType = "payment" | "login" | "signup" | "promo";
export type Outcome = "allow" | "challenge" | "hold" | "block";
export type CaseStatus = "open" | "approved" | "rejected" | "expired";
export type RuleCategory =
  "account_takeover" | "promo_abuse" | "transaction_fraud" | "mule_account";
export type AccountVerdict = "mule" | "cleared";
export type DeviceVerdict = "fraud" | "cleared";
export type PaymentVerdict = "fraud" | "genuine";
export type CheckResult = "passed" | "failed" | "no_answer";
export type Operator = "lt" | "lte" | "gt" | "gte" | "eq" | "ne";
export type Unit = "paise" | "hours" | "count" | "percent" | "times" | "yes_no";

export type CurrentUser = {
  id: string;
  email: string;
  role: Role;
  /** They signed in with a temporary password, and the API refuses everything else. */
  must_change_password: boolean;
};

export type StaffMember = {
  id: string;
  email: string;
  role: Role;
  is_active: boolean;
  /** Only while they have a temporary password. */
  password_expires_at: string | null;
  password_expired: boolean;
  created_at: string;
};

/** The API shows it this once. Only its hash is stored. */
export type TemporaryPassword = {
  email: string;
  password: string;
  expires_at: string;
};

export type ApiKey = {
  id: string;
  name: string;
  is_active: boolean;
  /** Another one after each new key. */
  version: string;
  /** Null unless the key from before still works. */
  old_key_works_until: string | null;
  created_at: string;
};

/** The API shows it this once. Only its hash is stored. */
export type NewApiKey = {
  name: string;
  key: string;
  old_key_works_until: string | null;
};

export type Page<T> = {
  items: T[];
  total: number;
  page: number;
  page_size: number;
};

export type Overview = {
  total_events: number;
  payments: number;
  allowed_payments: number;
  approval_rate: number | null;
  blocked_amount_paise: number;
  open_cases: number;
  /** How many customers those cases are about. */
  waiting_customers: number;
};

export type PaymentTotal = { payments: number; amount_paise: number };

export type Results = {
  payments: number;
  /** Blocked, or held and didn't go ahead. */
  fraud_stopped: PaymentTotal;
  /** Challenged, and the customer failed the extra check or didn't answer. */
  fraud_stopped_by_check: PaymentTotal;
  /** The others got through. */
  fraud_passed_check: PaymentTotal;
  /** The client hasn't said how the check ended. */
  fraud_check_unknown: PaymentTotal;
  fraud_allowed: PaymentTotal;
  fraud_approved: PaymentTotal;
  /** Includes payments that went through and that nobody reported. */
  genuine: PaymentTotal;
  genuine_stopped: PaymentTotal;
  /** Held or blocked, and nobody has said what they were. Not counted above. */
  waiting: PaymentTotal;
  /** The same for those that the extra check stopped. They have no case. */
  waiting_after_check: PaymentTotal;
  /** Didn't go ahead because the customer had stopped their payments. Not counted above. */
  stopped_by_customer: PaymentTotal;
  /** The part of it that was marked as fraud. */
  stopped_by_customer_fraud: PaymentTotal;
  half_decided_in_ms: number | null;
  almost_all_decided_in_ms: number | null;
  /** Most matches first. */
  rules: {
    rule_id: string;
    name: string;
    outcome: Outcome;
    enabled: boolean;
    fraud: number;
    genuine: number;
    waiting: number;
  }[];
};

export type ExtraCheck = {
  result: CheckResult;
  /** No if the customer had stopped their payments by then, even if the check was passed. */
  went_ahead: boolean;
  reported_at: string;
};

export type TransactionSummary = {
  decision_id: string;
  type: EventType;
  outcome: Outcome;
  customer_id: string;
  device_id: string;
  amount_paise: number | null;
  received_at: string;
  /** Null when nobody has said whether it was fraud. */
  verdict: PaymentVerdict | null;
  /** Null until the client says how it ended. Only challenged payments can have one. */
  extra_check: ExtraCheck | null;
};

export type TransactionDetail = TransactionSummary & {
  payee_id: string | null;
  promo_code: string | null;
  login_success: boolean | null;
  ip: string | null;
  occurred_at: string;
  idempotency_key: string;
  /** Null for made-up history, which RiskShield never decided on. */
  latency_ms: number | null;
  reasons: {
    /** Null when the customer had stopped their payments, which isn't a rule. */
    rule_id: string | null;
    rule_version: number | null;
    rule: string;
    outcome: Outcome;
    message: string;
  }[];
  facts: { name: string; label: string; unit: Unit; value: number }[];
  /** What was usual for the customer when the payment came in. Null for other events. */
  usual: {
    /** Counted up to 1,000. */
    payments: number;
    /** Null when there is nothing to compare with. */
    largest_paise: number | null;
    times_largest: number | null;
    /** To the same payee, before this one. */
    payee_payments: number;
    payee_fraud: number;
    payee_first_paid_at: string | null;
  } | null;
  case: { id: string; status: CaseStatus } | null;
  /** Newest first. */
  reviews: {
    verdict: PaymentVerdict;
    source: "client" | "staff" | "case";
    note: string | null;
    /** Null when the client reported it. */
    reviewed_by: string | null;
    created_at: string;
  }[];
};

export type CaseSummary = {
  id: string;
  status: CaseStatus;
  outcome: Outcome;
  customer_id: string;
  amount_paise: number;
  rule: string;
  created_at: string;
  /** Null for a blocked payment, which doesn't wait for staff. */
  decide_by: string | null;
  resolved_by: string | null;
  resolved_at: string | null;
  /** Who is working on it now. */
  taken_by: string | null;
};

/** A customer's open cases, together. */
export type WaitingCustomer = {
  customer_id: string;
  /** The one to open first. */
  case_id: string;
  held: number;
  blocked: number;
  amount_paise: number;
  rules: string[];
  /** Since when the first one has been waiting. */
  created_at: string;
  /** The shortest time left. Null if all of them were blocked. */
  decide_by: string | null;
  taken_by: string | null;
};

export type CaseDetail = {
  id: string;
  status: CaseStatus;
  created_at: string;
  /** Null for a blocked payment, which doesn't wait for staff. */
  decide_by: string | null;
  resolved_by: string | null;
  resolved_at: string | null;
  /** When the payment system first got a final answer, and whether it may send the money. */
  answered_at: string | null;
  go_ahead: boolean | null;
  /** Who is working on it now, and when it is free again unless they add a note. */
  taken_by: string | null;
  taken_until: string | null;
  transaction: TransactionDetail;
  /** The customer's payments are stopped now, so a held one can't be approved. */
  payments_stopped: boolean;
  notes: { id: string; author: string; body: string; created_at: string }[];
  /** How many of the customer's cases are open, also if there are too many to list below. */
  open_cases: number;
  /** The customer's other cases: open ones by time left, then those that were closed lately. */
  others: CaseSummary[];
};

export type CasesRejected = {
  rejected: string[];
  /** Someone had just decided on these, or their time had run out. */
  left_out: CaseSummary[];
};

export type AccountSummary = {
  account_id: string;
  verdict: AccountVerdict | null;
  payments_stopped: boolean;
  senders_24h: number;
  received_24h_paise: number;
  sent_24h_paise: number;
  passed_on_percent_24h: number;
};

export type AccountDetail = AccountSummary & {
  /** Newest first. */
  reviews: {
    account_id: string;
    verdict: AccountVerdict;
    note: string;
    reviewed_by: string;
    created_at: string;
    expires_at: string | null;
  }[];
  /** Newest first. */
  payment_stops: {
    /** False when payments were allowed again. */
    stopped: boolean;
    /** Only there when payments were allowed again. */
    note: string | null;
    /** Null when the customer's app stopped them. */
    changed_by: string | null;
    created_at: string;
  }[];
};

export type AccountLink = {
  account_id: string;
  verdict: AccountVerdict | null;
  payments: number;
  amount_paise: number;
  last_moved_at: string;
};

/** At most 50 accounts in all. The totals say how many there really are. */
export type AccountNetwork = {
  senders: AccountLink[];
  senders_total: number;
  receivers: AccountLink[];
  receivers_total: number;
};

export type DeviceSummary = {
  device_id: string;
  verdict: DeviceVerdict | null;
  customers: number;
  /** How many of them had a payment from it that turned out to be fraud. */
  customers_with_fraud_30d: number;
  first_used_at: string;
  last_used_at: string;
};

export type DeviceDetail = DeviceSummary & {
  /** First used it more than 30 days ago, so it may be their own phone. */
  long_time_customers: number;
  /** At most 50, those with the most fraud first. */
  used_by: {
    customer_id: string;
    first_used_at: string;
    last_used_at: string;
    payments: number;
    fraud_payments: number;
  }[];
  /** Newest first. */
  reviews: {
    device_id: string;
    verdict: DeviceVerdict;
    note: string;
    reviewed_by: string;
    created_at: string;
    expires_at: string | null;
  }[];
};

export type Condition = { field: string; op: Operator; value: number };
export type ConditionGroup = { all?: Condition[]; any?: Condition[] };

export type Rule = {
  id: string;
  name: string;
  category: RuleCategory;
  event_type: EventType;
  condition: ConditionGroup;
  outcome: Outcome;
  enabled: boolean;
  version: number;
  created_at: string;
  updated_at: string;
};

/** A rule as it was from one change to the next. */
export type RuleVersion = Omit<Rule, "id" | "updated_at"> & {
  /** Empty for the rules that RiskShield started with. */
  changed_by: string | null;
  reason: string | null;
  /** Empty if it needed none. */
  approval: RuleApproval | null;
  /** The earlier version that this one went back to. */
  same_as: number | null;
  /** Empty if it was off. */
  on_seconds: number | null;
  matched: number;
  /** Only for payments. */
  fraud: number | null;
  genuine: number | null;
  waiting: number | null;
};

export type RuleField = {
  name: string;
  label: string;
  unit: Unit;
  event_types: EventType[];
};

export type RuleFields = {
  fields: RuleField[];
  operators: Operator[];
  /** Another admin has to approve changes that affect payments. */
  approvals: boolean;
  /** How many there are besides you. */
  other_admins: number;
};

export type RuleApproval = {
  /** Empty while nobody has looked at a change that counts already. */
  by: string | null;
  at: string | null;
  /** It counted before anyone had approved it. */
  applied_first: boolean;
  maybe_one_person: boolean | null;
};

export type RuleChangeStatus =
  | "waiting"
  /** It counts already, but no other admin has looked at it. */
  | "unapproved"
  | "approved"
  | "rejected"
  | "withdrawn"
  /** The rule was changed in the meantime. */
  | "outdated"
  /** The person who asked is no longer an admin. */
  | "left"
  | "expired";

/** A whole rule at one moment. */
export type RuleSnapshot = Omit<
  Rule,
  "id" | "version" | "created_at" | "updated_at"
>;

/** A change that another admin has to approve. */
export type RuleChange = {
  id: string;
  rule_id: string;
  status: RuleChangeStatus;
  asked_by: string;
  /** You asked, so someone else has to approve it. */
  mine: boolean;
  created_at: string;
  /** Only while it waits. */
  waits_until: string | null;
  reason: string;
  before: RuleSnapshot;
  after: RuleSnapshot;
  /** The version that it made, if it counts. */
  applied_version: number | null;
  applied_first: boolean;
  decided_by: string | null;
  closed_at: string | null;
  /** Why it was rejected. */
  note: string | null;
  /** The asker and whoever decided, or you if you can still decide. */
  maybe_one_person: boolean | null;
};

export type SummaryProblem =
  | "nothing_open"
  | "private_data"
  | "limit_reached"
  | "key_refused"
  | "request_refused"
  | "unreachable"
  | "declined"
  | "check_failed"
  | "too_late";

/** What Claude wrote about a customer's open cases. */
export type AiSummary = {
  id: string;
  requested_by: string;
  written_at: string;
  what_happened: string;
  unusual: string;
  check_first: string;
  /** Who "payee A" and "device A" are. Claude doesn't know. */
  names: Record<string, string>;
  /** How many payments it is about, and how many were open then. */
  payments: number;
  open_payments: number;
  /** Other cases are open now. */
  out_of_date: boolean;
};

export type AiSummaryState = {
  can_ask: boolean;
  /** Someone has asked, and it is being written. */
  waiting: boolean;
  /** Why nothing came of the last time someone asked. */
  problem: SummaryProblem | null;
  /** The latest one, also while a new one is being written. */
  summary: AiSummary | null;
};

export type AlertKind =
  | "many_stopped"
  | "kill_switch"
  | "cases_waiting"
  | "rule_waiting"
  | "rule_applied";
export type SlackStatus = "sent" | "waiting" | "not_sent";

/** Something that needs a person. */
export type AlertItem = {
  id: string;
  kind: AlertKind;
  /** As sent to Slack, so without full account IDs. */
  message: string;
  created_at: string;
  slack: SlackStatus;
  /** Customers in a quarter of an hour, and how that usually is. */
  many_stopped: {
    customers_paying: number;
    customers_stopped: number;
    usual_customers_paying: number;
    usual_customers_stopped: number;
    rule_id: string;
    rule: string;
  } | null;
  /** Only the first few. Nobody in stopped_by means the customer did it. */
  accounts: { account_id: string; stopped_by: string | null }[];
  total_accounts: number;
  /** Only the first few, and what has become of them since. */
  rule_changes: {
    rule_id: string;
    rule: string;
    asked_by: string;
    status: RuleChangeStatus;
  }[];
  total_rule_changes: number;
};

export type AlertsPage = Page<AlertItem> & {
  /** Whether anything is looking for new alerts. */
  running: boolean;
};

export type AuditEntry = {
  id: string;
  created_at: string;
  actor: string | null;
  action: string;
  target_type: string | null;
  target_id: string | null;
  details: Record<string, unknown>;
  ip: string | null;
};

/** What decides, without the name. Sent when saving and when testing. */
export type RuleLogic = {
  event_type: string;
  outcome: string;
  condition: Record<string, unknown>;
};

/** What a limit would have changed, for fraud, genuine or unjudged payments. */
export type LimitEffect = {
  /** Went through at the time, but would have been stopped. */
  stopped: PaymentTotal;
  /** The other way round. */
  released: PaymentTotal;
  /** Payments with an extra check, compared with those that had one. */
  check_change: number;
};

export type LimitResult = {
  limit: number;
  matched: number;
  changed: number;
  case_change: number;
  /** Only for payments. */
  fraud: LimitEffect | null;
  genuine: LimitEffect | null;
  waiting: LimitEffect | null;
};

export type RuleLimitsResult = {
  checked: number;
  skipped: number;
  /** How much fraud there was to find. */
  fraud_payments: number;
  /** From low to high, the rule's own among them. */
  limits: LimitResult[];
};

export type RuleTestResult = {
  checked: number;
  /** Older events, from before the facts this rule uses were recorded. */
  skipped: number;
  matched: number;
  changed: number;
  case_change: number;
  /** Only for payments. */
  verdicts: {
    matched_fraud: number;
    matched_genuine: number;
    matched_waiting: number;
    /** Went through at the time, but would have been held or blocked. */
    fraud_stopped: PaymentTotal;
    genuine_stopped: PaymentTotal;
    /** Held or blocked at the time, but would have gone through. */
    fraud_released: PaymentTotal;
  } | null;
  changes: {
    before: Outcome;
    after: Outcome;
    events: number;
    amount_paise: number;
  }[];
  examples: {
    decision_id: string;
    customer_id: string;
    amount_paise: number | null;
    received_at: string;
    before: Outcome;
    after: Outcome;
  }[];
};
