import {
  Ban,
  Check,
  CircleCheck,
  CircleDashed,
  CircleDot,
  CirclePause,
  Clock,
  ClockAlert,
  OctagonPause,
  ShieldCheck,
  ShieldQuestion,
  TriangleAlert,
  UserX,
  X,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { formatNumber } from "@/lib/format";
import {
  ACCOUNT_VERDICTS,
  CASE_STATUSES,
  CHECK_ENDS,
  CHECK_RESULTS,
  DEVICE_VERDICTS,
  OUTCOMES,
  PAYMENT_VERDICTS,
  SLACK_STATUSES,
} from "@/lib/labels";
import type {
  AccountVerdict,
  CaseStatus,
  DeviceVerdict,
  ExtraCheck,
  Outcome,
  PaymentVerdict,
  SlackStatus,
} from "@/lib/types";
import { cn } from "@/lib/utils";

// Always an icon and a word, so nothing depends on seeing the colour.
const OUTCOME_STYLES = {
  allow: { icon: Check, className: "bg-green-100 text-green-900" },
  challenge: { icon: ShieldQuestion, className: "bg-amber-100 text-amber-900" },
  hold: { icon: CirclePause, className: "bg-orange-200 text-orange-950" },
  block: { icon: Ban, className: "bg-red-100 text-red-900" },
};

export const VERDICT_STYLES = {
  mule: { icon: UserX, className: "bg-red-100 text-red-900" },
  cleared: { icon: ShieldCheck, className: "bg-green-100 text-green-900" },
  fraud: { icon: TriangleAlert, className: "bg-red-100 text-red-900" },
  genuine: { icon: CircleCheck, className: "bg-green-100 text-green-900" },
};

const VERDICTS = { ...ACCOUNT_VERDICTS, ...PAYMENT_VERDICTS };

const STATUS_ICONS = {
  open: CircleDot,
  approved: Check,
  rejected: X,
  expired: ClockAlert,
};

export function OutcomeBadge({
  outcome,
  count = 1,
}: {
  outcome: Outcome;
  count?: number;
}) {
  const { icon: Icon, className } = OUTCOME_STYLES[outcome];
  return (
    <Badge className={cn("gap-1", className)}>
      <Icon aria-hidden="true" />
      {OUTCOMES[outcome]}
      {count > 1 && ` × ${formatNumber(count)}`}
    </Badge>
  );
}

export function VerdictBadge({
  verdict,
}: {
  verdict: AccountVerdict | PaymentVerdict;
}) {
  const { icon: Icon, className } = VERDICT_STYLES[verdict];
  return (
    <Badge className={cn("gap-1", className)}>
      <Icon aria-hidden="true" />
      {VERDICTS[verdict]}
    </Badge>
  );
}

export function DeviceVerdictBadge({ verdict }: { verdict: DeviceVerdict }) {
  const { icon: Icon, className } = VERDICT_STYLES[verdict];
  return (
    <Badge className={cn("gap-1", className)}>
      <Icon aria-hidden="true" />
      {DEVICE_VERDICTS[verdict]}
    </Badge>
  );
}

export function PaymentsStoppedBadge() {
  return (
    <Badge className="gap-1 bg-orange-200 text-orange-950">
      <OctagonPause aria-hidden="true" />
      Payments stopped
    </Badge>
  );
}

const CHECK_ICONS = { passed: Check, failed: X, no_answer: X };

/** Plain, because passing isn't always good: a thief with the customer's phone can do it too. */
export function ExtraCheckBadge({ check }: { check: ExtraCheck | null }) {
  const stopped = check?.result === "passed" && !check.went_ahead;
  const Icon =
    check === null
      ? CircleDashed
      : stopped
        ? OctagonPause
        : CHECK_ICONS[check.result];
  return (
    <Badge variant="outline" className="gap-1 bg-card">
      <Icon aria-hidden="true" />
      {check === null
        ? CHECK_ENDS.no_result
        : stopped
          ? CHECK_ENDS.customer_stopped
          : CHECK_RESULTS[check.result]}
    </Badge>
  );
}

export function CaseStatusBadge({ status }: { status: CaseStatus }) {
  const Icon = STATUS_ICONS[status];
  return (
    <Badge variant="outline" className="gap-1 bg-card">
      <Icon aria-hidden="true" />
      {CASE_STATUSES[status]}
    </Badge>
  );
}

const SLACK_ICONS = { sent: Check, waiting: Clock, not_sent: X };

export function SlackBadge({ status }: { status: SlackStatus }) {
  const Icon = SLACK_ICONS[status];
  return (
    <Badge variant="outline" className="gap-1 bg-card">
      <Icon aria-hidden="true" />
      {SLACK_STATUSES[status]}
    </Badge>
  );
}
