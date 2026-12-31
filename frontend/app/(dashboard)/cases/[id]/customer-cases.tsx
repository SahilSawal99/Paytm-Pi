"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { CaseStatusBadge, OutcomeBadge } from "@/components/badges";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { DateTime } from "@/components/date-time";
import { Link } from "@/components/link";
import { TimeLeft } from "@/components/time-left";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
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
  formatCount,
  formatDateTime,
  formatNumber,
  formatPaise,
  shortName,
} from "@/lib/format";
import { CASE_STATUSES } from "@/lib/labels";
import type { CaseDetail, CasesRejected, CaseSummary } from "@/lib/types";
import { withQuery } from "@/lib/use-url-filters";

const NOTICE = "customer-cases-holder";

/** This case with the customer's others. If those are open, staff can reject several at once. */
export function CustomerCases({
  item,
  me,
  noticeId,
}: {
  item: CaseDetail;
  me: string | undefined;
  /** Says who has the cases, if this one is open. */
  noticeId: string;
}) {
  const queryClient = useQueryClient();
  const [ticked, setTicked] = useState<ReadonlySet<string>>(new Set());
  // What the dialog asks about, even if someone decides on one of them while it's open.
  const [asked, setAsked] = useState<CaseSummary[]>([]);
  const [result, setResult] = useState<CasesRejected>();

  if (item.others.length === 0) return null;

  const several = item.others.some((other) => other.status === "open");
  const rows = [summaryOf(item), ...item.others];
  const open = rows.filter((row) => row.status === "open");
  const chosen = open.filter((row) => ticked.has(row.id));
  const holder = open[0]?.taken_by;
  const theirs = Boolean(holder) && holder !== me;

  function choose(ids: string[]) {
    setTicked(new Set(ids));
    setResult(undefined);
  }

  async function reject() {
    try {
      setResult(
        await api<CasesRejected>("/cases/reject", {
          method: "POST",
          body: { case_ids: asked.map((each) => each.id) },
        }),
      );
    } finally {
      // Also after a failure: someone else may have just taken them.
      await queryClient.invalidateQueries();
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>This customer&apos;s held and blocked payments</h2>
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="min-w-0 flex-1 basis-64 text-muted-foreground">
            {several
              ? "Tick the ones that were fraud to reject them together. To approve one, open it first."
              : "None of the others is waiting for a decision."}{" "}
            <Link
              href={withQuery("/transactions", {
                customer: item.transaction.customer_id,
              })}
              className="text-link hover:underline"
            >
              See all their transactions
            </Link>
          </p>
          {several && (
            <ConfirmDialog
              trigger={
                <Button
                  variant="outline"
                  disabled={theirs || chosen.length === 0}
                  aria-describedby={
                    theirs
                      ? item.status === "open"
                        ? noticeId
                        : NOTICE
                      : undefined
                  }
                  onClick={() => setAsked(chosen)}
                >
                  Reject{" "}
                  {chosen.length
                    ? formatCount(chosen.length, "payment")
                    : "payments"}
                </Button>
              }
              title={`Reject ${formatCount(asked.length, "payment")} of ${total(asked)}${asked.length > 1 ? " in total" : ""}?`}
              description={whatHappens(asked)}
              confirmLabel={`Reject ${formatCount(asked.length, "payment")}`}
              onConfirm={reject}
            />
          )}
        </div>
        {theirs && item.status !== "open" && (
          <p id={NOTICE} className="wrap-anywhere">
            {holder} has the open ones. To reject any, open one and take them
            over first.
          </p>
        )}
        <div role="status">{result && <Result {...result} />}</div>
        {item.open_cases > open.length && (
          <p>
            Only the {formatNumber(open.length)} most urgent of{" "}
            {formatNumber(item.open_cases)} open cases are listed.
          </p>
        )}
        <div className="max-h-96 overflow-y-auto rounded-lg border">
          <Table>
            <TableHeader className="bg-muted">
              <TableRow>
                {several && (
                  <TableHead className="w-10">
                    <Tick
                      label="Choose all open payments"
                      checked={chosen.length === open.length}
                      partly={chosen.length > 0}
                      disabled={theirs}
                      onChange={(all) =>
                        choose(all ? open.map((row) => row.id) : [])
                      }
                    />
                  </TableHead>
                )}
                <TableHead>Opened</TableHead>
                <TableHead className="text-right">Amount</TableHead>
                <TableHead>Decision</TableHead>
                <TableHead>Rule</TableHead>
                <TableHead>Status</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => (
                <TableRow key={row.id}>
                  {several && (
                    <TableCell>
                      {row.status === "open" && (
                        <Tick
                          label={`Choose the payment of ${formatPaise(row.amount_paise)} on ${formatDateTime(row.created_at)}`}
                          checked={ticked.has(row.id)}
                          disabled={theirs}
                          onChange={(add) =>
                            choose([
                              ...chosen
                                .map((each) => each.id)
                                .filter((id) => id !== row.id),
                              ...(add ? [row.id] : []),
                            ])
                          }
                        />
                      )}
                    </TableCell>
                  )}
                  <TableCell>
                    <DateTime value={row.created_at} />
                    {row.status === "open" && row.decide_by && (
                      <p className="text-muted-foreground">
                        <TimeLeft until={row.decide_by} />
                      </p>
                    )}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {row.id === item.id ? (
                      <>
                        {formatPaise(row.amount_paise)}
                        <p className="text-muted-foreground">This payment</p>
                      </>
                    ) : (
                      <Link
                        href={`/cases/${row.id}`}
                        className="text-link hover:underline"
                      >
                        {formatPaise(row.amount_paise)}
                      </Link>
                    )}
                  </TableCell>
                  <TableCell>
                    <OutcomeBadge outcome={row.outcome} />
                  </TableCell>
                  <TableCell className="max-w-60 truncate" title={row.rule}>
                    {row.rule}
                  </TableCell>
                  <TableCell>
                    <CaseStatusBadge status={row.status} />
                    {row.resolved_by && (
                      <p
                        className="mt-1 text-muted-foreground"
                        title={row.resolved_by}
                      >
                        by {shortName(row.resolved_by)}
                      </p>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </CardContent>
    </Card>
  );
}

function Tick({
  label,
  checked,
  partly = false,
  disabled,
  onChange,
}: {
  label: string;
  checked: boolean;
  /** Some of what it stands for is ticked. */
  partly?: boolean;
  disabled: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    // Easier to hit than the box itself.
    <label className="-m-2 flex w-fit p-2">
      <input
        type="checkbox"
        aria-label={label}
        className="size-4 accent-[var(--ring)]"
        checked={checked}
        disabled={disabled}
        ref={(box) => {
          if (box) box.indeterminate = partly && !checked;
        }}
        onChange={(event) => onChange(event.target.checked)}
      />
    </label>
  );
}

function Result({ rejected, left_out }: CasesRejected) {
  return (
    <>
      <p>
        {rejected.length
          ? `${formatCount(rejected.length, "payment")} rejected.`
          : "No payment was rejected."}
        {left_out.length > 0 &&
          ` ${formatNumber(left_out.length)} left out, because someone had just decided or the time had run out:`}
      </p>
      {left_out.length > 0 && (
        <ul className="list-disc pl-5">
          {left_out.map((each) => (
            <li key={each.id}>
              {formatPaise(each.amount_paise)}:{" "}
              {CASE_STATUSES[each.status].toLowerCase()}
              {each.resolved_by && ` by ${shortName(each.resolved_by)}`}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

const total = (payments: CaseSummary[]) =>
  formatPaise(payments.reduce((sum, each) => sum + each.amount_paise, 0));

function whatHappens(payments: CaseSummary[]) {
  const held = payments.filter((each) => each.decide_by !== null).length;
  const [them, their, were] =
    payments.length === 1
      ? ["it", "its case", "It was"]
      : ["them", "their cases", "They were"];
  return `This records ${them} as fraud and closes ${their}. ${
    held === 0
      ? `${were} blocked already, so nothing else changes.`
      : held === payments.length
        ? "The payment system is told not to send the money."
        : "The payment system is told not to send the money for the held ones. The others were blocked already."
  } You can't undo it.`;
}

/** The case on this page, as the list shows the others. */
function summaryOf({ transaction, ...item }: CaseDetail): CaseSummary {
  return {
    ...item,
    outcome: transaction.outcome,
    customer_id: transaction.customer_id,
    amount_paise: transaction.amount_paise ?? 0,
    rule: transaction.reasons[0]?.rule ?? "",
  };
}
