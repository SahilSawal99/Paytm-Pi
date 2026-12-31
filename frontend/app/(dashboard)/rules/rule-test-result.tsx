import { ArrowRight } from "lucide-react";

import { OutcomeBadge } from "@/components/badges";
import { DateTime } from "@/components/date-time";
import { Link } from "@/components/link";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  formatChange,
  formatCount,
  formatNumber,
  formatPaise,
  formatPercent,
} from "@/lib/format";
import type { Outcome, PaymentTotal, RuleTestResult } from "@/lib/types";

import { LeftOut, NothingChecked } from "./rule-replay";

/** What a rule would have done to past events, or what would have happened without it. */
export function TestResult({
  result,
  isPayment,
  turnedOff = false,
}: {
  result: RuleTestResult;
  isPayment: boolean;
  turnedOff?: boolean;
}) {
  if (result.checked === 0) return <NothingChecked skipped={result.skipped} />;
  return (
    <>
      <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        <Figure label="Events checked" value={formatNumber(result.checked)} />
        <Figure
          label={turnedOff ? "Matched" : "Would match"}
          value={formatNumber(result.matched)}
          detail={`${formatPercent(result.matched / result.checked)} of them`}
        />
        <Figure
          label="Decisions changed"
          value={formatNumber(result.changed)}
        />
        {isPayment && (
          <Figure
            label="Cases to review"
            value={formatChange(result.case_change)}
            detail="compared with before"
          />
        )}
      </dl>

      <LeftOut skipped={result.skipped} />

      {result.changes.length === 0 ? (
        <p className="text-muted-foreground">
          {result.matched === 0
            ? "No past event matches this rule."
            : turnedOff
              ? "Every matching event would have had the same decision without this rule."
              : "Every matching event already had this decision or a stronger one."}
        </p>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Decision would change</TableHead>
              <TableHead className="text-right">Events</TableHead>
              {isPayment && (
                <TableHead className="text-right">Amount</TableHead>
              )}
            </TableRow>
          </TableHeader>
          <TableBody>
            {result.changes.map((change) => (
              <TableRow key={`${change.before} ${change.after}`}>
                <TableCell>
                  <Change before={change.before} after={change.after} />
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatNumber(change.events)}
                </TableCell>
                {isPayment && (
                  <TableCell className="text-right tabular-nums">
                    {formatPaise(change.amount_paise)}
                  </TableCell>
                )}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}

      {result.verdicts && (
        <Verdicts
          matched={result.matched}
          verdicts={result.verdicts}
          turnedOff={turnedOff}
        />
      )}

      {result.examples.length > 0 && (
        <div>
          <h3 className="mb-2 text-sm font-medium">Latest examples</h3>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Received</TableHead>
                <TableHead>Customer</TableHead>
                {isPayment && (
                  <TableHead className="text-right">Amount</TableHead>
                )}
                <TableHead>Decision</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {result.examples.map((example) => (
                <TableRow key={example.decision_id}>
                  <TableCell>
                    <DateTime value={example.received_at} />
                  </TableCell>
                  <TableCell className="max-w-48 truncate">
                    {/* A new tab, so an unsaved rule isn't lost. */}
                    <Link
                      href={`/transactions/${example.decision_id}`}
                      target="_blank"
                      title={example.customer_id}
                      className="text-link hover:underline"
                    >
                      {example.customer_id}
                    </Link>
                  </TableCell>
                  {isPayment && (
                    <TableCell className="text-right tabular-nums">
                      {formatPaise(example.amount_paise ?? 0)}
                    </TableCell>
                  )}
                  <TableCell>
                    <Change before={example.before} after={example.after} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </>
  );
}

function Verdicts({
  matched,
  verdicts,
  turnedOff,
}: {
  matched: number;
  verdicts: NonNullable<RuleTestResult["verdicts"]>;
  turnedOff: boolean;
}) {
  const { fraud_stopped, genuine_stopped, fraud_released } = verdicts;
  if (matched === 0 && fraud_released.payments === 0) return null;
  const describe = (total: PaymentTotal, kind: string) =>
    `${formatCount(total.payments, `${kind} payment`)} worth ${formatPaise(total.amount_paise)}`;

  return (
    <div className="space-y-3">
      <h3 className="text-sm font-medium">
        How the matching payments turned out
      </h3>
      <dl className="grid grid-cols-3 gap-4 sm:grid-cols-4">
        <Figure label="Fraud" value={formatNumber(verdicts.matched_fraud)} />
        <Figure
          label="Genuine"
          value={formatNumber(verdicts.matched_genuine)}
          detail="or nobody reported them"
        />
        <Figure
          label="Not judged yet"
          value={formatNumber(verdicts.matched_waiting)}
          detail="because they were stopped"
        />
      </dl>
      {fraud_stopped.payments + genuine_stopped.payments > 0 && (
        <p className="text-sm">
          Of the payments that went through, this rule would have stopped{" "}
          {describe(fraud_stopped, "fraudulent")}, and{" "}
          {describe(genuine_stopped, "genuine")}.
        </p>
      )}
      {fraud_released.payments > 0 && (
        <p className="text-sm">
          Of the payments that were stopped,{" "}
          {turnedOff
            ? "turning this rule off would have let through"
            : "it would have let through"}{" "}
          {describe(fraud_released, "fraudulent")}.
        </p>
      )}
    </div>
  );
}

function Figure({
  label,
  value,
  detail,
}: {
  label: string;
  value: string;
  detail?: string;
}) {
  return (
    <div>
      <dt className="text-sm text-muted-foreground">{label}</dt>
      <dd className="text-2xl font-semibold">{value}</dd>
      {detail && <dd className="text-sm text-muted-foreground">{detail}</dd>}
    </div>
  );
}

function Change({ before, after }: { before: Outcome; after: Outcome }) {
  if (before === after) {
    return (
      <span className="flex items-center gap-1.5">
        <OutcomeBadge outcome={before} />
        <span className="text-sm text-muted-foreground">no change</span>
      </span>
    );
  }
  return (
    <span className="flex items-center gap-1.5">
      <OutcomeBadge outcome={before} />
      <ArrowRight className="size-4" role="img" aria-label="to" />
      <OutcomeBadge outcome={after} />
    </span>
  );
}
