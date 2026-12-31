"use client";

import dynamic from "next/dynamic";
import { useState, useSyncExternalStore } from "react";

import { VerdictBadge } from "@/components/badges";
import { DateTime } from "@/components/date-time";
import { FilterSelect } from "@/components/filter-select";
import { Link } from "@/components/link";
import { QueryView } from "@/components/query-view";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { accountPath, formatNumber, formatPaise } from "@/lib/format";
import { TIME_RANGES } from "@/lib/labels";
import type { AccountNetwork } from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { withQuery } from "@/lib/use-url-filters";

const MoneyGraph = dynamic(
  () => import("./money-graph").then((module) => module.MoneyGraph),
  { ssr: false, loading: () => <Skeleton className="h-96" /> },
);

/** Who paid this account and who it paid, as a graph and as a table. */
export function Network({ id }: { id: string }) {
  const [range, setRange] = useState("24h");
  const query = useApi<AccountNetwork>(
    withQuery(`${accountPath(id)}/network`, { range }),
    { live: true, list: true },
  );

  return (
    <Card>
      <CardHeader className="flex flex-wrap items-end justify-between gap-3">
        <CardTitle>
          <h2>Where the money came from and went</h2>
        </CardTitle>
        <FilterSelect
          label="Time range"
          value={range}
          onChange={setRange}
          options={TIME_RANGES}
        />
      </CardHeader>
      <CardContent>
        <QueryView query={query}>
          {(network) => <NetworkContent id={id} network={network} />}
        </QueryView>
      </CardContent>
    </Card>
  );
}

function NetworkContent({
  id,
  network,
}: {
  id: string;
  network: AccountNetwork;
}) {
  const isWide = useIsWide();
  const { senders, senders_total, receivers, receivers_total } = network;
  const shown = senders.length + receivers.length;
  const total = senders_total + receivers_total;
  if (total === 0) {
    return (
      <p className="text-muted-foreground">
        No money moved in or out in this period. Payments that were held or
        blocked don&apos;t count unless staff approved them.
      </p>
    );
  }

  const rows = [
    ...senders.map((link) => ({ ...link, direction: "Paid in" })),
    ...receivers.map((link) => ({ ...link, direction: "Paid out" })),
  ];
  return (
    <div className="space-y-4">
      {/* Too small to read on a phone, where the table says the same. */}
      {isWide && <MoneyGraph id={id} network={network} />}
      {shown < total && (
        <p className="text-muted-foreground">
          Showing the {formatNumber(shown)} largest of {formatNumber(total)}{" "}
          accounts: {formatNumber(senders.length)} of{" "}
          {formatNumber(senders_total)} that paid in, and{" "}
          {formatNumber(receivers.length)} of {formatNumber(receivers_total)}{" "}
          that were paid.
        </p>
      )}
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Direction</TableHead>
            <TableHead>Account</TableHead>
            <TableHead className="text-right">Payments</TableHead>
            <TableHead className="text-right">Amount</TableHead>
            <TableHead>Last payment</TableHead>
            <TableHead>Review</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((link) => (
            <TableRow key={`${link.direction} ${link.account_id}`}>
              <TableCell>{link.direction}</TableCell>
              <TableCell className="max-w-60 truncate">
                <Link
                  href={accountPath(link.account_id)}
                  title={link.account_id}
                  className="text-link hover:underline"
                >
                  {link.account_id}
                </Link>
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {formatNumber(link.payments)}
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {formatPaise(link.amount_paise)}
              </TableCell>
              <TableCell>
                <DateTime value={link.last_moved_at} />
              </TableCell>
              <TableCell>
                {link.verdict ? <VerdictBadge verdict={link.verdict} /> : "–"}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

const WIDE = "(min-width: 48rem)";

function useIsWide(): boolean {
  return useSyncExternalStore(
    (onChange) => {
      const query = window.matchMedia(WIDE);
      query.addEventListener("change", onChange);
      return () => query.removeEventListener("change", onChange);
    },
    () => window.matchMedia(WIDE).matches,
    () => false,
  );
}
