"use client";

import { OutcomeBadge } from "@/components/badges";
import { DateTime } from "@/components/date-time";
import { Link } from "@/components/link";
import { PagedTable } from "@/components/paged-table";
import { QueryView } from "@/components/query-view";
import { TimeLeft } from "@/components/time-left";
import { TableCell, TableHead, TableRow } from "@/components/ui/table";
import { formatPaise, shortName } from "@/lib/format";
import type { Page, WaitingCustomer } from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { withQuery } from "@/lib/use-url-filters";

/** One line for each customer with open cases. */
export function WaitingTable({
  me,
  filters,
  onPage,
}: {
  me: string | undefined;
  filters: { outcome: string; taken: string; page: string };
  onPage: (page: number) => void;
}) {
  const query = useApi<Page<WaitingCustomer>>(
    withQuery("/cases/waiting", filters),
    { live: true, list: true },
  );
  const { outcome, taken } = filters;

  return (
    <QueryView query={query}>
      {(data) => (
        <PagedTable
          data={data}
          onPage={onPage}
          empty={
            outcome ? (
              <p>No cases match these filters.</p>
            ) : taken === "me" ? (
              <p>
                You don&apos;t have any cases. To take a customer&apos;s, open
                one and choose “Take this case” or “Take all cases”.
              </p>
            ) : taken === "nobody" ? (
              <p>There are no open cases left to take.</p>
            ) : (
              <p>No open cases. Everything has been reviewed.</p>
            )
          }
          header={
            <TableRow>
              <TableHead>Customer</TableHead>
              <TableHead>Time left</TableHead>
              <TableHead>Payments</TableHead>
              <TableHead className="text-right">Amount</TableHead>
              <TableHead>Rules</TableHead>
              <TableHead className="max-xl:hidden">Taken by</TableHead>
            </TableRow>
          }
          row={(item) => {
            const mine = item.taken_by === me;
            const rules = item.rules.join(", ");
            return (
              <TableRow key={item.customer_id} className="relative">
                <TableCell className="max-w-60 truncate">
                  <Link
                    href={`/cases/${item.case_id}`}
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
                <TableCell>
                  {item.decide_by ? (
                    <TimeLeft until={item.decide_by} />
                  ) : (
                    "No time limit"
                  )}
                  <p className="text-muted-foreground">
                    Since <DateTime value={item.created_at} />
                  </p>
                </TableCell>
                <TableCell>
                  <div className="flex gap-1">
                    {item.held > 0 && (
                      <OutcomeBadge outcome="hold" count={item.held} />
                    )}
                    {item.blocked > 0 && (
                      <OutcomeBadge outcome="block" count={item.blocked} />
                    )}
                  </div>
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatPaise(item.amount_paise)}
                </TableCell>
                <TableCell className="max-w-60 truncate" title={rules}>
                  {rules}
                </TableCell>
                <TableCell className="max-w-30 truncate max-xl:hidden">
                  {item.taken_by
                    ? mine
                      ? "You"
                      : shortName(item.taken_by)
                    : "–"}
                </TableCell>
              </TableRow>
            );
          }}
        />
      )}
    </QueryView>
  );
}
