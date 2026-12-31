"use client";

import { ArrowRight, FlaskConical, ListOrdered } from "lucide-react";
import { useRef, useState } from "react";

import { OutcomeBadge } from "@/components/badges";
import { DateTime } from "@/components/date-time";
import { FilterSelect } from "@/components/filter-select";
import { Link } from "@/components/link";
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
import {
  formatChange,
  formatCount,
  formatNumber,
  formatPaise,
  formatPercent,
} from "@/lib/format";
import { TIME_RANGES } from "@/lib/labels";
import type {
  Outcome,
  PaymentTotal,
  RuleField,
  RuleLimitsResult,
  RuleLogic,
  RuleTestResult,
} from "@/lib/types";

import {
  type Comparison,
  describeCondition,
  hasLimit,
  LimitComparison,
  OTHER_LIMITS,
} from "./rule-limits";
import { LeftOut, NothingChecked } from "./rule-replay";
import { type ConditionInput, parseValue, valueToInput } from "./rule-values";

type FormRule = {
  event_type: string;
  outcome: string;
  match: string;
  conditions: ConditionInput[];
};

/** The last result. `of` says what was in the form, to notice changes made since. */
type Shown =
  | { kind: "test"; of: string; isPayment: boolean; result: RuleTestResult }
  | ({ kind: "limits"; of: string } & Comparison);

/** Replays the rule in the form, saved or not, on past events. */
export function RuleTest({
  ruleId,
  form,
  fields,
  getLogic,
  onUseLimit,
}: {
  ruleId?: string;
  /** What's in the form now, mistakes included. */
  form: FormRule;
  fields: RuleField[];
  /** The form's rule, or null if it has mistakes, which the form then shows. */
  getLogic: () => Promise<RuleLogic | null>;
  /** Puts a limit in the form. Leave out for people who can't change rules. */
  onUseLimit?: (index: number, value: string) => void;
}) {
  const [range, setRange] = useState("7d");
  const [busy, setBusy] = useState<Shown["kind"] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [shown, setShown] = useState<Shown | null>(null);
  // For comparing limits: which condition, and what's typed for the other limits.
  const [picked, setPicked] = useState(0);
  const [texts, setTexts] = useState<string[]>([]);
  const latest = useRef(0);

  const fieldOf = ({ field }: ConditionInput) =>
    fields.find(({ name }) => name === field)!;
  const choices = form.conditions.flatMap((condition, index) =>
    hasLimit(condition) ? [{ condition, index }] : [],
  );

  /** Another limit in the form doesn't change the result of comparing them. */
  const contents = (kind: Shown["kind"], compared?: number) =>
    JSON.stringify([
      kind,
      range,
      { ...form, conditions: undefined },
      form.conditions.map(({ field, op, value }, index) =>
        index === compared ? [field, op] : [field, op, value],
      ),
    ]);

  /** Null if it didn't work, or if another request was made in the meantime. */
  async function replay<Result>(
    kind: Shown["kind"],
    path: string,
    extra?: object,
  ): Promise<Result | null> {
    const request = ++latest.current;
    setError(null);
    const logic = await getLogic();
    if (!logic) {
      setBusy(null);
      setError("Correct the conditions above first.");
      return null;
    }
    setBusy(kind);
    try {
      const result = await api<Result>(path, {
        method: "POST",
        body: { ...logic, range, rule_id: ruleId ?? null, ...extra },
      });
      return request === latest.current ? result : null;
    } catch (problem) {
      if (request === latest.current) {
        setShown(null);
        setError(
          problem instanceof Error ? problem.message : "Please try again.",
        );
      }
      return null;
    } finally {
      if (request === latest.current) setBusy(null);
    }
  }

  async function run() {
    const result = await replay<RuleTestResult>("test", "/rules/test");
    if (!result) return;
    const isPayment = form.event_type === "payment";
    setShown({ kind: "test", of: contents("test"), isPayment, result });
  }

  /** Without limits, the server suggests some around the rule's own. */
  async function compare(index: number, limits?: number[]) {
    setPicked(index);
    const result = await replay<RuleLimitsResult>("limits", "/rules/limits", {
      condition_index: index,
      limits: limits ?? null,
    });
    if (!result) return;
    const condition = form.conditions[index];
    const field = fieldOf(condition);
    const own = parseValue(condition.value, field.unit)!;
    const others = result.limits
      .filter(({ limit }) => limit !== own)
      .map(({ limit }) => valueToInput(limit, field.unit));
    setTexts(Array.from({ length: OTHER_LIMITS }, (_, i) => others[i] ?? ""));
    setShown({
      kind: "limits",
      of: contents("limits", index),
      index,
      field,
      op: condition.op,
      own,
      outcome: form.outcome,
      isPayment: form.event_type === "payment",
      allTime: range === "all",
      result,
    });
  }

  function currentLimit({ index, field, op }: Comparison) {
    const now = form.conditions[index];
    if (now?.field !== field.name || now.op !== op) return undefined;
    return parseValue(now.value, field.unit);
  }

  const outdated =
    shown !== null &&
    shown.of !==
      contents(shown.kind, shown.kind === "limits" ? shown.index : undefined);

  return (
    <Card className="max-w-3xl">
      <CardHeader>
        <CardTitle>
          <h2>Test on past events</h2>
        </CardTitle>
        <CardDescription>
          See what this rule would have done, before you save it or turn it on,
          or compare other limits for one of its numbers. Testing changes
          nothing.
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
          <Button variant="secondary" onClick={run} disabled={busy !== null}>
            <FlaskConical aria-hidden="true" />
            {busy === "test" ? "Testing…" : "Run test"}
          </Button>
          {choices.length > 0 && (
            <Button
              variant="secondary"
              onClick={() =>
                compare(
                  (choices.find(({ index }) => index === picked) ?? choices[0])
                    .index,
                )
              }
              disabled={busy !== null}
            >
              <ListOrdered aria-hidden="true" />
              {busy === "limits" ? "Comparing…" : "Compare limits"}
            </Button>
          )}
        </div>
        {error && (
          <Alert variant="destructive">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        {shown && (
          <section
            aria-label={
              shown.kind === "test" ? "Test result" : "Comparison of limits"
            }
            className="space-y-5"
          >
            {outdated && (
              <Alert>
                <AlertDescription>
                  {shown.kind === "test"
                    ? "You've changed something since this test. Run it again to update the result."
                    : "You've changed something since this comparison. Compare again to update it."}
                </AlertDescription>
              </Alert>
            )}
            {shown.result.checked === 0 ? (
              <NothingChecked skipped={shown.result.skipped} />
            ) : shown.kind === "test" ? (
              <Result result={shown.result} isPayment={shown.isPayment} />
            ) : (
              <LimitComparison
                comparison={shown}
                choices={Object.fromEntries(
                  choices.map(({ condition, index }) => [
                    index,
                    describeCondition(condition, fieldOf(condition)),
                  ]),
                )}
                picked={String(picked)}
                onPick={(index) => compare(Number(index))}
                texts={texts}
                onTexts={setTexts}
                onCompare={(limits) => compare(shown.index, limits)}
                busy={busy !== null}
                inForm={currentLimit(shown)}
                onUse={
                  onUseLimit &&
                  ((limit) =>
                    onUseLimit(
                      shown.index,
                      valueToInput(limit, shown.field.unit),
                    ))
                }
              />
            )}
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

      {result.verdicts && (
        <Verdicts matched={result.matched} verdicts={result.verdicts} />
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
}: {
  matched: number;
  verdicts: NonNullable<RuleTestResult["verdicts"]>;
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
          Of the payments that were stopped, it would have let through{" "}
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
