"use client";

import { ArrowRight, FlaskConical } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { OutcomeBadge } from "@/components/badges";
import { DateTime } from "@/components/date-time";
import { FilterSelect } from "@/components/filter-select";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { api } from "@/lib/api";
import { formatNumber, formatPaise, formatPercent } from "@/lib/format";
import { TIME_RANGES } from "@/lib/labels";
import type { Outcome, RuleLogic, RuleTestResult } from "@/lib/types";

/** Replays the rule in the form, saved or not, on past events. */
export function RuleTest({
  ruleId,
  current,
  getLogic,
}: {
  ruleId?: string;
  /** Identifies what's in the form now, to notice edits made after a test. */
  current: string;
  /** The form's rule, or null if it has mistakes, which the form then shows. */
  getLogic: () => Promise<RuleLogic | null>;
}) {
  const [range, setRange] = useState("7d");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [test, setTest] = useState<{
    of: string;
    isPayment: boolean;
    result: RuleTestResult;
  } | null>(null);

  const now = `${range} ${current}`;

  async function run() {
    setError(null);
    const logic = await getLogic();
    if (!logic) {
      setError("Correct the conditions above first.");
      return;
    }
    setBusy(true);
    try {
      const result = await api<RuleTestResult>("/rules/test", {
        method: "POST",
        body: { ...logic, range, rule_id: ruleId ?? null },
      });
      setTest({ of: now, isPayment: logic.event_type === "payment", result });
    } catch (problem) {
      setTest(null);
      setError(
        problem instanceof Error ? problem.message : "Please try again.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="max-w-3xl">
      <CardHeader>
        <CardTitle>
          <h2>Test on past events</h2>
        </CardTitle>
        <CardDescription>
          See what this rule would have done, before you save it or turn it on.
          Testing changes nothing.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        <div className="flex flex-wrap items-end gap-3">
          <FilterSelect
            label="Time range"
            value={range}
            onChange={setRange}
            options={TIME_RANGES}
          />
          <Button variant="secondary" onClick={run} disabled={busy}>
            <FlaskConical aria-hidden="true" />
            {busy ? "Testing…" : "Run test"}
          </Button>
        </div>
        {error && (
          <Alert variant="destructive">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        {test && (
          <section aria-label="Test result" className="space-y-5">
            {test.of !== now && (
              <Alert>
                <AlertDescription>
                  You&apos;ve changed something since this test. Run it again
                  to update the result.
                </AlertDescription>
              </Alert>
            )}
            <Result result={test.result} isPayment={test.isPayment} />
          </section>
        )}
      </CardContent>
    </Card>
  );
}

function Result({
  result,
  isPayment,
}: {
  result: RuleTestResult;
  isPayment: boolean;
}) {
  if (result.checked === 0 && result.skipped > 0) {
    return (
      <p className="text-muted-foreground">
        Every event of this type in this period is from before RiskShield
        recorded the facts this rule uses, so there&apos;s nothing to test on
        yet. Events left out: {formatNumber(result.skipped)}.
      </p>
    );
  }
  if (result.checked === 0) {
    return (
      <p className="text-muted-foreground">
        There were no events of this type in this period, so there&apos;s
        nothing to test on.
      </p>
    );
  }
  const reviewed = result.matched_approved + result.matched_rejected;

  return (
    <>
      <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        <Figure label="Events checked" value={formatNumber(result.checked)} />
        <Figure
          label="Would match"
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
            value={
              result.case_change > 0
                ? `+${formatNumber(result.case_change)}`
                : formatNumber(result.case_change)
            }
            detail="compared with before"
          />
        )}
      </dl>

      {result.skipped > 0 && (
        <p className="text-sm text-muted-foreground">
          Left out: {formatNumber(result.skipped)} older{" "}
          {result.skipped === 1 ? "event" : "events"}, from before RiskShield
          recorded the facts this rule uses.
        </p>
      )}

      {result.changes.length === 0 ? (
        <p className="text-muted-foreground">
          {result.matched === 0
            ? "No past event matches this rule."
            : "Every matching event already had this decision or a stronger one."}
        </p>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Decision would change</TableHead>
              <TableHead className="text-right">Events</TableHead>
              {isPayment && <TableHead className="text-right">Amount</TableHead>}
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

      {isPayment && result.matched > 0 && (
        <p className="text-sm">
          {reviewed === 0
            ? "Staff haven't reviewed any of the matching payments, so this can't show how many were really fraud."
            : `Staff have reviewed ${formatNumber(reviewed)} of the matching payments: ${formatNumber(result.matched_rejected)} rejected as fraud and ${formatNumber(result.matched_approved)} approved as genuine.`}
        </p>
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
