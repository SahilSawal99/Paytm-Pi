import { describeRuleChange } from "@/lib/describe-rule";
import {
  accountPath,
  devicePath,
  formatCount,
  formatDateTime,
  formatPaise,
} from "@/lib/format";
import type { AuditEntry, RuleField, RuleSnapshot } from "@/lib/types";

/** One readable sentence per entry, and where to look at the thing it's about. */
export function describeEntry(
  { action, actor, details, target_id }: AuditEntry,
  /** To name the facts that rules use. Undefined while they're loading. */
  fields?: RuleField[],
): {
  text: string;
  href?: string;
} {
  const rule = { href: `/rules/${target_id}` };
  const caseLink = { href: `/cases/${target_id}` };
  const transaction = { href: `/transactions/${target_id}` };
  const account = { href: accountPath(String(details.account_id)) };
  const device = { href: devicePath(String(details.device_id)) };
  const payment = () =>
    `${formatPaise(Number(details.amount_paise))} from ${details.customer_id}`;
  // Entries from before cases were taken per customer don't say how many.
  const several = Number(details.cases ?? 1) > 1;
  const cases = () =>
    `${formatCount(Number(details.cases), "case")} of ${details.customer_id}`;

  switch (action) {
    case "login.succeeded":
      return { text: "Signed in" };
    case "login.failed":
      return { text: `Failed to sign in as ${details.email}` };
    case "logout":
      return { text: "Signed out" };
    case "password.changed":
      return { text: "Changed their password" };
    case "password.refused":
      return { text: "Gave a wrong current password when changing it" };
    case "password.reset":
      return {
        // Nobody is signed in when it's done with the command.
        text: `Gave ${details.email} a temporary password${actor ? "" : ", with the command"}`,
      };
    case "staff.added":
      return {
        text: `Added ${details.email} to the staff, as an ${details.role}`,
      };
    case "staff.role_changed":
      return {
        text: `Changed ${details.email} from ${details.before} to ${details.after}`,
      };
    case "staff.disabled":
      return { text: `Disabled ${details.email}` };
    case "staff.enabled":
      return {
        text: `Enabled ${details.email} as an ${details.role}, with a temporary password`,
      };
    case "key.added":
      return { text: `Added API key “${details.name}”` };
    case "key.replaced":
      return {
        text: `Replaced API key “${details.name}”. The old one ${
          details.old_key_works_until
            ? `works until ${formatDateTime(String(details.old_key_works_until))}`
            : "stopped at once"
        }`,
      };
    case "key.disabled":
      return { text: `Switched off API key “${details.name}”` };
    case "key.enabled":
      return {
        text: `Switched on API key “${details.name}” again, with a new key`,
      };
    case "rule.created":
      return { text: `Created rule “${details.name}”${why(details)}`, ...rule };
    case "rule.updated":
      return {
        text: `Edited rule “${details.name}”${unapproved(details)}${changesOf(details, fields)}${why(details)}`,
        ...rule,
      };
    case "rule.enabled":
      return {
        text: `Turned on rule “${details.name}”${unapproved(details)}${why(details)}`,
        ...rule,
      };
    case "rule.disabled":
      return {
        text: `Turned off rule “${details.name}”${unapproved(details)}${why(details)}`,
        ...rule,
      };
    case "rule.asked":
      return {
        text: `Asked for approval to change rule “${details.name}”${changesOf(details, fields)}${why(details)}`,
        ...rule,
      };
    case "rule.approved":
      return {
        text: `Approved a change by ${details.asked_by} to rule “${details.name}”${changesOf(details, fields)}${why(details)}`,
        ...rule,
      };
    case "rule.rejected":
      return {
        text: `Rejected a change by ${details.asked_by} to rule “${details.name}”${why(details)}`,
        ...rule,
      };
    case "rule.withdrawn":
      return {
        text: `Withdrew their change to rule “${details.name}”`,
        ...rule,
      };
    case "rule.looked_at":
      return {
        text: `Approved version ${details.checked_version} of rule “${details.name}”, which ${details.asked_by} had applied without approval`,
        ...rule,
      };
    case "case.approved":
      return { text: `Approved payment: ${payment()}`, ...caseLink };
    case "case.rejected":
      return { text: `Rejected payment: ${payment()}`, ...caseLink };
    case "case.taken":
      return {
        text: several ? `Took ${cases()}` : `Took a case: ${payment()}`,
        ...caseLink,
      };
    case "case.taken_over":
      return {
        text: several
          ? `Took over ${cases()} from ${details.from}`
          : `Took over a case from ${details.from}: ${payment()}`,
        ...caseLink,
      };
    case "case.given_back":
      return {
        text: several
          ? `Gave back ${cases()}`
          : `Gave back a case: ${payment()}`,
        ...caseLink,
      };
    case "case.note_added":
      return { text: "Added a note to a case", ...caseLink };
    case "case.summary_requested":
      return {
        text: `Asked for an AI summary about ${details.customer_id}`,
        ...caseLink,
      };
    case "account.marked_mule":
      return {
        text: `Marked account ${details.account_id} as a mule`,
        ...account,
      };
    case "account.cleared":
      return { text: `Cleared account ${details.account_id}`, ...account };
    case "account.payments_stopped":
      return {
        text: `Stopped payments from ${details.account_id}`,
        ...account,
      };
    case "account.payments_allowed":
      return {
        text: `Allowed payments from ${details.account_id} again`,
        ...account,
      };
    case "device.marked_fraud":
      return {
        text: `Marked device ${details.device_id} as used for fraud`,
        ...device,
      };
    case "device.cleared":
      return { text: `Cleared device ${details.device_id}`, ...device };
    case "payment.marked_fraud":
      return { text: `Marked as fraud: ${payment()}`, ...transaction };
    case "payment.marked_genuine":
      return { text: `Marked as genuine: ${payment()}`, ...transaction };
    default:
      return { text: action };
  }
}

function changesOf(
  { before, after }: AuditEntry["details"],
  fields?: RuleField[],
): string {
  if (!fields) return "";
  const changes = describeRuleChange(
    before as RuleSnapshot,
    after as RuleSnapshot,
    fields,
  );
  return `. ${changes.join("; ")}`;
}

const unapproved = ({ without_approval }: AuditEntry["details"]) =>
  without_approval ? " without approval" : "";

const why = ({ reason }: AuditEntry["details"]) =>
  reason ? `. Reason: ${reason}` : "";
