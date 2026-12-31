"use client";

import { CaseStatusBadge, OutcomeBadge } from "@/components/badges";
import { DateTime } from "@/components/date-time";
import { FilterSelect } from "@/components/filter-select";
import { Link } from "@/components/link";
import { PageHeader } from "@/components/page-header";
import { PagedTable } from "@/components/paged-table";
import { QueryView } from "@/components/query-view";
import { TableCell, TableHead, TableRow } from "@/components/ui/table";
import { formatPaise } from "@/lib/format";
import { CASE_STATUSES, OUTCOMES } from "@/lib/labels";
import type { CaseSummary, Page } from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { useUrlFilters, withQuery } from "@/lib/use-url-filters";

const STATUS_OPTIONS = { ...CASE_STATUSES, all: "All cases" };
const OUTCOME_OPTIONS = { hold: OUTCOMES.hold, block: OUTCOMES.block };

export function CasesView() {
  const filters = useUrlFilters();
  const status = filters.get("status") || "open";
  const outcome = filters.get("outcome");
  const query = useApi<Page<CaseSummary>>(
    withQuery("/cases", {
      status: status === "all" ? "" : status,
      outcome,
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
          onChange={(value) => filters.update({ status: value })}
          options={STATUS_OPTIONS}
        />
        <FilterSelect
          label="Decision"
          value={outcome}
          onChange={(value) => filters.update({ outcome: value })}
          options={OUTCOME_OPTIONS}
          all="Hold and block"
        />
      </div>
      <QueryView query={query}>
        {(data) => (
          <PagedTable
            data={data}
            onPage={(page) => filters.update({ page: String(page) })}
            empty={
              status === "open" && !outcome ? (
                <p>No open cases. Everything has been reviewed.</p>
              ) : (
                <p>No cases match these filters.</p>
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
              </TableRow>
            }
            row={(item) => (
              <TableRow key={item.id} className="relative">
                <TableCell>
                  <DateTime value={item.created_at} />
                </TableCell>
                <TableCell className="max-w-60 truncate">
                  <Link
                    href={`/cases/${item.id}`}
                    title={item.customer_id}
                    className="text-link after:absolute after:inset-0 hover:underline"
                  >
                    {item.customer_id}
                  </Link>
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
              </TableRow>
            )}
          />
        )}
      </QueryView>
    </>
  );
}
