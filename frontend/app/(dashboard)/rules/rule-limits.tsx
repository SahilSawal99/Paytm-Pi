"use client";

import { type FormEvent, type ReactNode, useState } from "react";

import { FilterSelect } from "@/components/filter-select";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { FieldError } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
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
  formatPaiseChange,
  formatValue,
} from "@/lib/format";
import { OPERATORS } from "@/lib/labels";
import type {
  LimitEffect,
  LimitResult,
  Operator,
  RuleField,
  RuleLimitsResult,
} from "@/lib/types";

import { LeftOut } from "./rule-replay";
import { type ConditionInput, parseValue, UNIT_HELP } from "./rule-values";

/** Next to the rule's own limit, which is always there too. */
export const OTHER_LIMITS = 6;
/** With less fraud than this, one payment more or less already looks like a trend. */
const ENOUGH_FRAUD = 10;

export type Comparison = {
  /** The place of the condition in the rule. */
  index: number;
  field: RuleField;
  op: string;
  /** The rule's own limit at the time. */
  own: number;
  outcome: string;
  isPayment: boolean;
  allTime: boolean;
  result: RuleLimitsResult;
};

/** The others match one exact value, so there's no limit to raise or lower. */
export const hasLimit = ({ op }: ConditionInput) =>
  ["lt", "lte", "gt", "gte"].includes(op);

/** Such as "Payment amount: at least ₹20,000". Without the amount while it's a mistake. */
export function describeInput(
  { op, value }: ConditionInput,
  { label, unit }: RuleField,
): string {
  const parsed = parseValue(value, unit);
  const limit = parsed === null ? "" : ` ${formatValue(parsed, unit)}`;
  return `${label}: ${OPERATORS[op as Operator]}${limit}`;
}

export function LimitComparison({
  comparison,
  choices,
  picked,
  onPick,
  texts,
  onTexts,
  onCompare,
  busy,
  inForm,
  onUse,
}: {
  comparison: Comparison;
  /** The conditions that have a limit, by their place in the rule. */
  choices: Record<string, string>;
  picked: string;
  onPick: (index: string) => void;
  /** What's typed for the other limits. */
  texts: string[];
  onTexts: (texts: string[]) => void;
  onCompare: (limits: number[]) => void;
  busy: boolean;
  /** The limit in the form now. Undefined if the form has another condition in this place. */
  inForm: number | null | undefined;
  /** Leave out for people who can't change rules. */
  onUse?: (limit: number) => void;
}) {
  const { field, op, own, result } = comparison;
  const columns = columnsFor(comparison);
  const show = (limit: number) => formatValue(limit, field.unit);
  const fits = inForm !== undefined;
  const taken =
    inForm !== own && result.limits.some(({ limit }) => limit === inForm);

  return (
    <>
      {fits && (
        <>
          {Object.keys(choices).length > 1 ? (
            <FilterSelect
              label="Number to compare"
              value={picked}
              onChange={onPick}
              options={choices}
            />
          ) : (
            <h3 className="text-sm font-medium">{choices[picked]}</h3>
          )}
          <OtherLimits
            unit={field.unit}
            texts={texts}
            onTexts={onTexts}
            onCompare={onCompare}
            busy={busy}
          />
        </>
      )}

      {comparison.isPayment && result.fraud_payments < ENOUGH_FRAUD && (
        <Alert>
          <AlertDescription>
            {result.fraud_payments === 0
              ? "No fraud is known in this period, so this can't show which limit would stop more of it."
              : `Only ${formatCount(result.fraud_payments, "fraud payment")} in this period, so these differences may be chance.`}
            {!comparison.allTime && " A longer time range may say more."}
          </AlertDescription>
        </Alert>
      )}

      <div className="space-y-2">
        <p className="text-sm text-muted-foreground">
          {comparison.isPayment
            ? "Each line is the difference from what really happened, if the rule had used that limit."
            : "Each line is what the rule would have done with that limit."}{" "}
          Events checked: {formatNumber(result.checked)}.
        </p>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>
                <span className="inline-block first-letter:uppercase">
                  {OPERATORS[op as Operator]}
                </span>
              </TableHead>
              {columns.map(({ title }) => (
                <TableHead key={title} className="text-right whitespace-normal">
                  {title}
                </TableHead>
              ))}
              {onUse && fits && (
                <TableHead>
                  <span className="sr-only">Use</span>
                </TableHead>
              )}
            </TableRow>
          </TableHeader>
          <TableBody>
            {result.limits.map((row) => (
              <TableRow
                key={row.limit}
                className={row.limit === own ? "bg-muted/50" : undefined}
              >
                <TableCell className="font-medium tabular-nums">
                  {show(row.limit)}
                  {row.limit === own && (
                    <Badge variant="outline" className="sm:ml-2 max-sm:flex">
                      Current
                    </Badge>
                  )}
                </TableCell>
                {columns.map(({ title, cell }) => (
                  <TableCell key={title} className="text-right tabular-nums">
                    {cell(row)}
                  </TableCell>
                ))}
                {onUse && fits && (
                  <TableCell className="text-right">
                    <UseLimit
                      name={show(row.limit)}
                      used={row.limit === inForm}
                      isOwn={row.limit === own}
                      onUse={() => onUse(row.limit)}
                    />
                  </TableCell>
                )}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>

      <div role="status">
        {taken && (
          <p className="text-sm font-medium">
            {show(inForm as number)} is in the form above, but it isn&apos;t
            saved yet.
          </p>
        )}
      </div>

      {comparison.isPayment && (
        <Notes comparison={comparison} titles={columns.map((c) => c.title)} />
      )}
      <LeftOut skipped={result.skipped} />
    </>
  );
}

/** Stays a button when it's used, so that keyboard users don't lose their place. */
function UseLimit({
  name,
  used,
  isOwn,
  onUse,
}: {
  name: string;
  used: boolean;
  isOwn: boolean;
  onUse: () => void;
}) {
  if (used && isOwn) return null;
  return (
    <Button
      variant="outline"
      size="sm"
      aria-disabled={used}
      aria-label={used ? `In the form: ${name}` : `Use this limit: ${name}`}
      onClick={used ? undefined : onUse}
    >
      {used ? "In the form" : "Use this limit"}
    </Button>
  );
}

function OtherLimits({
  unit,
  texts,
  onTexts,
  onCompare,
  busy,
}: {
  unit: RuleField["unit"];
  texts: string[];
  onTexts: (texts: string[]) => void;
  onCompare: (limits: number[]) => void;
  busy: boolean;
}) {
  // Mistakes are only shown after trying, not while someone is still typing.
  const [tried, setTried] = useState(false);
  const typed = texts.filter((text) => text.trim() !== "");
  const limits = typed.flatMap((text) => parseValue(text, unit) ?? []);
  const problem =
    limits.length < typed.length
      ? UNIT_HELP[unit].error
      : typed.length === 0
        ? "Enter at least one limit."
        : null;

  function submit(event: FormEvent) {
    event.preventDefault();
    setTried(problem !== null);
    if (problem === null) onCompare(limits);
  }

  return (
    <form onSubmit={submit} noValidate>
      <fieldset className="space-y-2">
        <legend className="mb-1 text-sm font-medium">Other limits</legend>
        <div className="flex flex-wrap items-center gap-2">
          {texts.map((text, place) => (
            <Input
              key={place}
              aria-label={`Other limit ${place + 1}`}
              aria-invalid={
                tried && text.trim() !== "" && parseValue(text, unit) === null
              }
              inputMode="decimal"
              className="w-24"
              value={text}
              onChange={({ target }) =>
                onTexts(
                  texts.map((old, i) => (i === place ? target.value : old)),
                )
              }
            />
          ))}
          {UNIT_HELP[unit].suffix && (
            <span className="text-sm text-muted-foreground">
              {UNIT_HELP[unit].suffix}
            </span>
          )}
          <Button type="submit" variant="outline" disabled={busy}>
            Compare these
          </Button>
        </div>
        {tried && problem && <FieldError>{problem}</FieldError>}
      </fieldset>
    </form>
  );
}

type Column = { title: string; cell: (row: LimitResult) => ReactNode };

/** Leaves out what never differs, unless it's what this kind of rule is for. */
function columnsFor({ result, outcome, isPayment }: Comparison): Column[] {
  if (!isPayment) {
    return [
      { title: "Would match", cell: (row) => formatNumber(row.matched) },
      { title: "Decisions changed", cell: (row) => formatNumber(row.changed) },
    ];
  }
  const checks = outcome === "challenge";
  const differs = (of: (row: LimitResult) => number) =>
    result.limits.some((row) => of(row) !== 0);
  const effects = [
    { kind: "Fraud", of: (row: LimitResult) => row.fraud!, main: true },
    { kind: "Genuine", of: (row: LimitResult) => row.genuine!, main: true },
    { kind: "Unjudged", of: (row: LimitResult) => row.waiting!, main: false },
  ];
  const columns: Column[] = [];
  for (const { kind, of, main } of effects) {
    if (!checks) continue;
    if (main || differs((row) => of(row).check_change)) {
      columns.push({
        title: `${kind} checked`,
        cell: (row) => <Change value={of(row).check_change} />,
      });
    }
  }
  for (const { kind, of, main } of effects) {
    const moved = (row: LimitResult) =>
      of(row).stopped.payments + of(row).released.payments;
    if ((main && !checks) || differs(moved)) {
      columns.push({
        title: `${kind} stopped`,
        cell: (row) => <Stopped effect={of(row)} />,
      });
    }
  }
  if (!checks || differs((row) => row.case_change)) {
    columns.push({
      title: "Cases",
      cell: (row) => <Change value={row.case_change} />,
    });
  }
  return columns;
}

const noChange = <span className="text-muted-foreground">No change</span>;

const Change = ({ value }: { value: number }) =>
  value === 0 ? noChange : formatChange(value);

function Stopped({ effect: { stopped, released } }: { effect: LimitEffect }) {
  if (stopped.payments + released.payments === 0) return noChange;
  return (
    <>
      {formatChange(stopped.payments - released.payments)}
      <span className="block text-xs text-muted-foreground">
        {stopped.payments > 0 && released.payments > 0
          ? `${formatNumber(stopped.payments)} more, ${formatNumber(released.payments)} fewer`
          : formatPaiseChange(stopped.amount_paise - released.amount_paise)}
      </span>
    </>
  );
}

function Notes({
  comparison: { outcome },
  titles,
}: {
  comparison: Comparison;
  titles: string[];
}) {
  return (
    <p className="text-sm text-muted-foreground">
      Genuine payments include those that nobody has reported.
      {outcome === "challenge" &&
        " Nobody knows how an extra check that never took place would have ended, so those payments count as checked, not as stopped."}
      {titles.some((title) => title.startsWith("Unjudged")) &&
        " Unjudged payments were stopped, and nobody has said yet what they were."}
    </p>
  );
}
