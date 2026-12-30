import {
  Ban,
  Check,
  CircleDot,
  CirclePause,
  ShieldQuestion,
  X,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { CASE_STATUSES, OUTCOMES } from "@/lib/labels";
import type { CaseStatus, Outcome } from "@/lib/types";
import { cn } from "@/lib/utils";

// Always an icon and a word, so nothing depends on seeing the colour.
const OUTCOME_STYLES = {
  allow: { icon: Check, className: "bg-green-100 text-green-900" },
  challenge: { icon: ShieldQuestion, className: "bg-amber-100 text-amber-900" },
  hold: { icon: CirclePause, className: "bg-orange-200 text-orange-950" },
  block: { icon: Ban, className: "bg-red-100 text-red-900" },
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

export function CaseStatusBadge({ status }: { status: CaseStatus }) {
  const Icon = STATUS_ICONS[status];
  return (
    <Badge variant="outline" className="gap-1 bg-card">
      <Icon aria-hidden="true" />
      {CASE_STATUSES[status]}
    </Badge>
  );
}
