import {
  Ban,
  Check,
  CircleDot,
  CirclePause,
  ShieldCheck,
  ShieldQuestion,
  UserX,
  X,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { ACCOUNT_VERDICTS, CASE_STATUSES, OUTCOMES } from "@/lib/labels";
import type { AccountVerdict, CaseStatus, Outcome } from "@/lib/types";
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
};

const STATUS_ICONS = { open: CircleDot, approved: Check, rejected: X };

export function OutcomeBadge({ outcome }: { outcome: Outcome }) {
  const { icon: Icon, className } = OUTCOME_STYLES[outcome];
  return (
    <Badge className={cn("gap-1", className)}>
      <Icon aria-hidden="true" />
      {OUTCOMES[outcome]}
    </Badge>
  );
}

export function VerdictBadge({ verdict }: { verdict: AccountVerdict }) {
  const { icon: Icon, className } = VERDICT_STYLES[verdict];
  return (
    <Badge className={cn("gap-1", className)}>
      <Icon aria-hidden="true" />
      {ACCOUNT_VERDICTS[verdict]}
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
