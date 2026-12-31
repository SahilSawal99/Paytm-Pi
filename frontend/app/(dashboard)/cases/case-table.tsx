"use client";

import { CaseStatusBadge, OutcomeBadge } from "@/components/badges";
import { DateTime } from "@/components/date-time";
import { Link } from "@/components/link";
import { PagedTable } from "@/components/paged-table";
import { QueryView } from "@/components/query-view";
import { TimeLeft } from "@/components/time-left";
import { TableCell, TableHead, TableRow } from "@/components/ui/table";
import { formatPaise, shortName } from "@/lib/format";
import type { CaseSummary, Page } from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { withQuery } from "@/lib/use-url-filters";

/** One line for each payment: closed cases, or all of them. */
export function CaseTable({
  me,
  filters,
  onPage,
}: {
  me: string | undefined;
  /** An empty status means all. */
  filters: { status: string; outcome: string; page: string };
  onPage: (page: number) => void;
}) {
  const query = useApi<Page<CaseSummary>>(withQuery("/cases", filters), {
    live: true,
    list: true,
  });
  // Nobody is working on a closed case any more.
  const showHolder = filters.status === "";

  return (
    <QueryView query={query}>
      {(data) => (
        <PagedTable
          data={data}
          onPage={onPage}
          empty={<p>No cases match these filters.</p>}
          header={
            <TableRow>
              <TableHead>Opened</TableHead>
              <TableHead>Customer</TableHead>
              <TableHead className="text-right">Amount</TableHead>
              <TableHead>Decision</TableHead>
              <TableHead>Rule</TableHead>
              <TableHead>Status</TableHead>
              {showHolder && (
                <TableHead className="max-xl:hidden">Taken by</TableHead>
              )}
            </TableRow>
          }
          row={(item) => {
            const mine = item.taken_by === me;
            return (
              <TableRow key={item.id} className="relative">
                <TableCell>
                  <DateTime value={item.created_at} />
                  {item.status === "open" && item.decide_by && (
                    <p className="text-muted-foreground">
                      <TimeLeft until={item.decide_by} />
                    </p>
                  )}
                </TableCell>
                <TableCell className="max-w-60 truncate">
                  <Link
                    href={`/cases/${item.id}`}
                    title={item.customer_id}
                    className="text-link after:absolute after:inset-0 hover:underline"
                  >
                    {item.customer_id}
                  </Link>
                  {/* Where the column for this doesn't fit. */}
                  {item.taken_by && (
                    <p className="truncate text-muted-foreground xl:hidden">
                      Taken by {mine ? "you" : shortName(item.taken_by)}
                    </p>
                  )}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatPaise(item.amount_paise)}
                </TableCell>
                <TableCell>
                  <OutcomeBadge outcome={item.outcome} />
                </TableCell>
                <TableCell className="max-w-60 truncate" title={item.rule}>
                  {item.rule}
                </TableCell>
                <TableCell>
                  <CaseStatusBadge status={item.status} />
                </TableCell>
                {showHolder && (
                  <TableCell className="max-w-30 truncate max-xl:hidden">
                    {item.taken_by
                      ? mine
                        ? "You"
                        : shortName(item.taken_by)
                      : "–"}
                  </TableCell>
                )}
              </TableRow>
            );
          }}
        />
      )}
    </QueryView>
  );
}
