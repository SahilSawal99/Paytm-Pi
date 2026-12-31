"use client";

import { CaseStatusBadge, OutcomeBadge } from "@/components/badges";
import { DateTime } from "@/components/date-time";
import { FilterSelect } from "@/components/filter-select";
import { Link } from "@/components/link";
import { PageHeader } from "@/components/page-header";
import { PagedTable } from "@/components/paged-table";
import { QueryView } from "@/components/query-view";
import { TimeLeft } from "@/components/time-left";
import { TableCell, TableHead, TableRow } from "@/components/ui/table";
import { formatPaise } from "@/lib/format";
import { CASE_STATUSES, OUTCOMES } from "@/lib/labels";
import type { CaseSummary, Page } from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { useUrlFilters, withQuery } from "@/lib/use-url-filters";

const STATUS_OPTIONS = { ...CASE_STATUSES, all: "All cases" };
const OUTCOME_OPTIONS = { hold: OUTCOMES.hold, block: OUTCOMES.block };
const TAKEN_OPTIONS = { me: "Mine", nobody: "Not taken" };

export function CasesView({ me }: { me: string | undefined }) {
  const filters = useUrlFilters();
  const status = filters.get("status") || "open";
  const outcome = filters.get("outcome");
  // Nobody is working on a closed case any more.
  const taken = status === "open" ? filters.get("taken") : "";
  const showHolder = status === "open" || status === "all";
  // Colleagues' addresses all end the same way. The case's own page shows the whole one.
  const nameOf = (holder: string, you: string) =>
    holder === me ? you : holder.split("@")[0];
  const query = useApi<Page<CaseSummary>>(
    withQuery("/cases", {
      status: status === "all" ? "" : status,
      outcome,
      taken,
      page: filters.get("page"),
    }),
    { live: true, list: true },
  );

  return (
    <>
      <PageHeader
        title="Cases"
        description="Held and blocked payments. The longest-waiting open case comes first."
      />
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <FilterSelect
          label="Status"
          value={status}
          onChange={(value) => filters.update({ status: value, taken: "" })}
          options={STATUS_OPTIONS}
        />
        <FilterSelect
          label="Decision"
          value={outcome}
          onChange={(value) => filters.update({ outcome: value })}
          options={OUTCOME_OPTIONS}
          all="Hold and block"
        />
        {status === "open" && (
          <FilterSelect
            label="Show"
            value={taken}
            onChange={(value) => filters.update({ taken: value })}
            options={TAKEN_OPTIONS}
            all="Everyone's"
          />
        )}
      </div>
      <QueryView query={query}>
        {(data) => (
          <PagedTable
            data={data}
            onPage={(page) => filters.update({ page: String(page) })}
            empty={
              status !== "open" || outcome ? (
                <p>No cases match these filters.</p>
              ) : taken === "me" ? (
                <p>
                  You don&apos;t have any cases. To take one, open it and choose
                  “Take this case”.
                </p>
              ) : taken === "nobody" ? (
                <p>There are no open cases left to take.</p>
              ) : (
                <p>No open cases. Everything has been reviewed.</p>
              )
            }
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
            row={(item) => (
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
                      Taken by {nameOf(item.taken_by, "you")}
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
                    {item.taken_by ? nameOf(item.taken_by, "You") : "–"}
                  </TableCell>
                )}
              </TableRow>
            )}
          />
        )}
      </QueryView>
    </>
  );
}
