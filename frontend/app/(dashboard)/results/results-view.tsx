"use client";

import { OutcomeBadge } from "@/components/badges";
import { FilterSelect } from "@/components/filter-select";
import { Link } from "@/components/link";
import { PageHeader } from "@/components/page-header";
import { Message, QueryView } from "@/components/query-view";
import { Stat } from "@/components/stat";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableFooter,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  formatCount,
  formatMilliseconds,
  formatNumber,
  formatPaise,
  formatShare,
} from "@/lib/format";
import { TIME_RANGES } from "@/lib/labels";
import type { PaymentTotal, Results } from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { useUrlFilters, withQuery } from "@/lib/use-url-filters";

const GRID = "grid gap-4 sm:grid-cols-2 xl:grid-cols-4";

export function ResultsView() {
  const filters = useUrlFilters();
  const range = filters.get("range") || "30d";
  const query = useApi<Results>(withQuery("/results", { range }), {
    list: true,
  });

  return (
    <>
      <PageHeader
        title="Results"
        description="How payments were decided, compared with how they turned out."
      >
        <FilterSelect
          label="Payments from"
          value={range}
          onChange={(value) => filters.update({ range: value })}
          options={TIME_RANGES}
        />
      </PageHeader>
      <QueryView
        query={query}
        loading={
          <div className={GRID}>
            {Array.from({ length: 4 }, (_, index) => (
              <Skeleton key={index} className="h-32 rounded-xl" />
            ))}
          </div>
        }
      >
        {(results) =>
          results.payments === 0 ? (
            <Message>
              <p>No payments in this period, so there&apos;s nothing to measure.</p>
            </Message>
          ) : (
            <div className="space-y-4">
              <Figures results={results} />
              <NotCounted results={results} range={range} />
              <Fraud results={results} range={range} />
              <Rules rules={results.rules} />
              <Limits />
            </div>
          )
        }
      </QueryView>
    </>
  );
}

const add = (...totals: PaymentTotal[]): PaymentTotal => ({
  payments: totals.reduce((sum, total) => sum + total.payments, 0),
  amount_paise: totals.reduce((sum, total) => sum + total.amount_paise, 0),
});

const stoppedFraud = (results: Results) =>
  add(results.fraud_stopped, results.fraud_stopped_by_check);

const gotThrough = (results: Results) =>
  add(
    results.fraud_allowed,
    results.fraud_passed_check,
    results.fraud_check_unknown,
    results.fraud_approved,
  );

/** The payments behind a figure. */
const listOf = (range: string, filters: Record<string, string>) =>
  withQuery("/transactions", {
    ...filters,
    range: range === "all" ? "" : range,
  });

function Figures({ results }: { results: Results }) {
  const stopped = stoppedFraud(results);
  const missed = gotThrough(results);
  const fraud = add(stopped, missed);
  const { genuine, genuine_stopped } = results;
  return (
    <div className={GRID}>
      <Stat
        label="Fraud stopped"
        value={formatShare(stopped.payments, fraud.payments)}
      >
        {fraud.payments === 0
          ? "No payment was marked as fraud"
          : `${formatNumber(stopped.payments)} of ${formatCount(fraud.payments, "payment")}, and ${formatShare(stopped.amount_paise, fraud.amount_paise)} of the money`}
      </Stat>
      <Stat
        label="Fraud that got through"
        value={formatPaise(missed.amount_paise)}
      >
        In {formatCount(missed.payments, "payment")}
      </Stat>
      <Stat
        label="Genuine payments stopped"
        value={formatShare(genuine_stopped.payments, genuine.payments)}
      >
        {formatNumber(genuine_stopped.payments)} of{" "}
        {formatCount(genuine.payments, "genuine payment")}
      </Stat>
      <Stat
        label="Decision time"
        value={formatMilliseconds(results.almost_all_decided_in_ms)}
      >
        {results.half_decided_in_ms === null
          ? "Only made-up history, which no rule has checked"
          : `99% took this long or less, and half took ${formatMilliseconds(results.half_decided_in_ms)} or less`}
      </Stat>
    </div>
  );
}

function NotCounted({ results, range }: { results: Results; range: string }) {
  const {
    waiting,
    waiting_after_check,
    stopped_by_customer,
    stopped_by_customer_fraud,
  } = results;
  if (
    add(waiting, waiting_after_check, stopped_by_customer).payments === 0
  )
    return null;
  return (
    <div className="space-y-1 text-sm text-muted-foreground">
      {waiting.payments > 0 && (
        <p>
          Not counted: {formatCount(waiting.payments, "held or blocked payment")}{" "}
          worth {formatPaise(waiting.amount_paise)} that nobody has judged yet.{" "}
          <Link href="/cases" className="text-link hover:underline">
            Review cases
          </Link>
        </p>
      )}
      {waiting_after_check.payments > 0 && (
        <p>
          Not counted: {formatCount(waiting_after_check.payments, "payment")}{" "}
          worth {formatPaise(waiting_after_check.amount_paise)}, stopped by the
          extra check, that nobody has judged yet.{" "}
          <Link
            href={listOf(range, { check: "not_passed" })}
            className="text-link hover:underline"
          >
            See payments stopped by the check
          </Link>
        </p>
      )}
      {stopped_by_customer.payments > 0 && (
        <p>
          Not counted: {formatCount(stopped_by_customer.payments, "payment")}{" "}
          worth {formatPaise(stopped_by_customer.amount_paise)}, which
          didn&apos;t go ahead because the customer had stopped their payments.{" "}
          {stopped_by_customer_fraud.payments > 0 &&
            `Of these, ${formatNumber(stopped_by_customer_fraud.payments)} worth ${formatPaise(stopped_by_customer_fraud.amount_paise)} ${stopped_by_customer_fraud.payments === 1 ? "was" : "were"} marked as fraud. `}
          <Link
            href="/accounts?show=stopped"
            className="text-link hover:underline"
          >
            See who has payments stopped now
          </Link>
        </p>
      )}
    </div>
  );
}

function Fraud({ results, range }: { results: Results; range: string }) {
  const fraud = add(stoppedFraud(results), gotThrough(results));
  const fraudOf = (filter: Record<string, string>) =>
    listOf(range, { verdict: "fraud", ...filter });
  const rows: {
    label: string;
    detail: string;
    total: PaymentTotal;
    href?: string;
  }[] = [
    {
      label: "Held or blocked",
      detail: "Stopped, because the payment didn't go ahead",
      total: results.fraud_stopped,
    },
    {
      label: "Failed or didn't answer the extra check",
      detail: "Stopped, because the payment didn't go ahead",
      total: results.fraud_stopped_by_check,
      href: fraudOf({ check: "not_passed" }),
    },
    {
      label: "Allowed",
      detail: "Got through, because no rule matched",
      total: results.fraud_allowed,
      href: fraudOf({ outcome: "allow" }),
    },
    {
      label: "Passed the extra check",
      detail: "Got through",
      total: results.fraud_passed_check,
      href: fraudOf({ check: "passed" }),
    },
    {
      label: "Extra check without a result",
      detail:
        "Counts as got through, because the client didn't say how it ended",
      total: results.fraud_check_unknown,
      href: fraudOf({ check: "no_result" }),
    },
    {
      label: "Approved by staff",
      detail: "Got through: held at first, then approved in its case",
      total: results.fraud_approved,
    },
  ];

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>What happened to fraud</h2>
        </CardTitle>
      </CardHeader>
      <CardContent>
        {fraud.payments === 0 ? (
          <p className="text-muted-foreground">
            No payment from this period was marked as fraud. Staff can do that
            on the payment&apos;s page, and clients by sending a report to{" "}
            <code>POST /v1/reports</code>.
          </p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Result</TableHead>
                <TableHead className="text-right">Payments</TableHead>
                <TableHead className="text-right">Amount</TableHead>
                <TableHead className="text-right">Share of amount</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map(({ label, detail, total, href }) => (
                <TableRow key={label}>
                  <TableCell className="min-w-48 whitespace-normal">
                    {href && total.payments > 0 ? (
                      <Link
                        href={href}
                        className="font-medium text-link hover:underline"
                      >
                        {label}
                      </Link>
                    ) : (
                      <span className="font-medium">{label}</span>
                    )}
                    <p className="text-muted-foreground">{detail}</p>
                  </TableCell>
                  <Amounts total={total} of={fraud} />
                </TableRow>
              ))}
            </TableBody>
            <TableFooter>
              <TableRow>
                <TableCell>All fraud</TableCell>
                <Amounts total={fraud} of={fraud} />
              </TableRow>
            </TableFooter>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}

function Amounts({ total, of }: { total: PaymentTotal; of: PaymentTotal }) {
  return (
    <>
      <NumberCell>{formatNumber(total.payments)}</NumberCell>
      <NumberCell>{formatPaise(total.amount_paise)}</NumberCell>
      <NumberCell>{formatShare(total.amount_paise, of.amount_paise)}</NumberCell>
    </>
  );
}

function Rules({ rules }: { rules: Results["rules"] }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>How each rule did</h2>
        </CardTitle>
        <CardDescription>
          How the payments that matched each rule turned out. A payment counts
          for every rule it matched. Editing a rule doesn&apos;t restart its
          counts.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {rules.length === 0 ? (
          <p className="text-muted-foreground">No payment rule is on.</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Rule</TableHead>
                <TableHead>Decision</TableHead>
                <TableHead className="text-right">Matched</TableHead>
                <TableHead className="text-right">Fraud</TableHead>
                <TableHead className="text-right">Genuine</TableHead>
                <TableHead className="text-right">Not judged yet</TableHead>
                <TableHead className="text-right">Fraud share</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rules.map(({ fraud, genuine, waiting, ...rule }) => (
                <TableRow key={rule.rule_id}>
                  <TableCell className="min-w-48 whitespace-normal">
                    <Link
                      href={`/rules/${rule.rule_id}`}
                      className="font-medium text-link hover:underline"
                    >
                      {rule.name}
                    </Link>
                    {!rule.enabled && (
                      <span className="text-muted-foreground"> (off)</span>
                    )}
                  </TableCell>
                  <TableCell>
                    <OutcomeBadge outcome={rule.outcome} />
                  </TableCell>
                  <NumberCell>
                    {formatNumber(fraud + genuine + waiting)}
                  </NumberCell>
                  <NumberCell>{formatNumber(fraud)}</NumberCell>
                  <NumberCell>{formatNumber(genuine)}</NumberCell>
                  <NumberCell>{formatNumber(waiting)}</NumberCell>
                  <NumberCell>{formatShare(fraud, fraud + genuine)}</NumberCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}

function NumberCell({ children }: { children: React.ReactNode }) {
  return <TableCell className="text-right tabular-nums">{children}</TableCell>;
}

function Limits() {
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>What to keep in mind</h2>
        </CardTitle>
      </CardHeader>
      <CardContent>
        <ul className="list-disc space-y-2 pl-5 text-muted-foreground">
          <li>
            A payment that went through counts as genuine until someone reports
            it, so fraud that nobody reports makes these figures look better
            than they are.
          </li>
          <li>
            Fraud is often reported days later, so the most recent days look
            better at first.
          </li>
          <li>
            Money that a mule passes on is counted each time it moves.
          </li>
          <li>
            How an extra check ended is what the client says. Honest customers
            fail or give up too, so those payments count only once someone says
            what they were.
          </li>
          <li>
            Only payments have verdicts, so rules that check promos, logins or
            signups aren&apos;t here.
          </li>
          <li>
            Decision time is how long RiskShield took to decide. Saving the
            decision and sending the answer come on top.
          </li>
        </ul>
      </CardContent>
    </Card>
  );
}
