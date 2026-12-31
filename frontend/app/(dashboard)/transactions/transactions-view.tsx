"use client";

import { Search } from "lucide-react";

import {
  ExtraCheckBadge,
  OutcomeBadge,
  VerdictBadge,
} from "@/components/badges";
import { DateTime } from "@/components/date-time";
import { FilterSelect } from "@/components/filter-select";
import { Link } from "@/components/link";
import { PageHeader } from "@/components/page-header";
import { PagedTable } from "@/components/paged-table";
import { QueryView } from "@/components/query-view";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { TableCell, TableHead, TableRow } from "@/components/ui/table";
import { formatPaise } from "@/lib/format";
import {
  CHECK_ENDS,
  EVENT_TYPES,
  OUTCOMES,
  PAYMENT_VERDICTS,
  TIME_RANGES,
} from "@/lib/labels";
import type { Page, TransactionSummary } from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { useUrlFilters, withQuery } from "@/lib/use-url-filters";

const { all: ANY_TIME, ...RANGES } = TIME_RANGES;

export function TransactionsView() {
  const filters = useUrlFilters();
  const values = {
    type: filters.get("type"),
    outcome: filters.get("outcome"),
    check: filters.get("check"),
    verdict: filters.get("verdict"),
    range: filters.get("range"),
    customer: filters.get("customer"),
  };
  const filtered = Object.values(values).some(Boolean);
  const query = useApi<Page<TransactionSummary>>(
    withQuery("/transactions", { ...values, page: filters.get("page") }),
    { live: true, list: true },
  );

  return (
    <>
      <PageHeader
        title="Transactions"
        description="Every event and its decision, newest first. Updates by itself."
      />

      <div className="mb-4 flex flex-wrap items-end gap-3">
        <FilterSelect
          label="Type"
          value={values.type}
          onChange={(type) => filters.update({ type })}
          options={EVENT_TYPES}
          all="All types"
        />
        <FilterSelect
          label="Decision"
          value={values.outcome}
          onChange={(outcome) => filters.update({ outcome })}
          options={OUTCOMES}
          all="All decisions"
        />
        <FilterSelect
          label="Extra check"
          value={values.check}
          onChange={(check) => filters.update({ check })}
          options={CHECK_ENDS}
          all="Any or none"
        />
        <FilterSelect
          label="Verdict"
          value={values.verdict}
          onChange={(verdict) => filters.update({ verdict })}
          options={PAYMENT_VERDICTS}
          all="Any or none"
        />
        <FilterSelect
          label="Time range"
          value={values.range}
          onChange={(range) => filters.update({ range })}
          options={RANGES}
          all={ANY_TIME}
        />
        <form
          // A new key refills the box when the address changes, such as with Back.
          key={values.customer}
          role="search"
          className="flex items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            const form = new FormData(event.currentTarget);
            filters.update({ customer: String(form.get("customer")).trim() });
          }}
        >
          <label className="flex flex-col gap-1 text-sm font-medium">
            Customer ID starts with
            <Input
              name="customer"
              defaultValue={values.customer}
              maxLength={100}
              className="bg-card font-normal"
            />
          </label>
          <Button type="submit" variant="outline">
            <Search aria-hidden="true" />
            Search
          </Button>
        </form>
        {filtered && (
          <Button variant="ghost" onClick={filters.clear}>
            Clear filters
          </Button>
        )}
      </div>

      <QueryView query={query}>
        {(data) => (
          <PagedTable
            data={data}
            onPage={(page) => filters.update({ page: String(page) })}
            empty={
              filtered ? (
                <p>No transactions match these filters.</p>
              ) : (
                <p>
                  No transactions yet. They appear here as soon as an event is
                  sent to <code>POST /v1/decisions</code>.
                </p>
              )
            }
            header={
              <TableRow>
                <TableHead>Received</TableHead>
                <TableHead>Type</TableHead>
                <TableHead>Customer</TableHead>
                <TableHead className="text-right">Amount</TableHead>
                <TableHead>Decision</TableHead>
                <TableHead>Verdict</TableHead>
              </TableRow>
            }
            row={(item) => (
              <TableRow key={item.decision_id} className="relative">
                <TableCell>
                  <DateTime value={item.received_at} />
                </TableCell>
                <TableCell>{EVENT_TYPES[item.type]}</TableCell>
                <TableCell className="max-w-60 truncate">
                  <Link
                    href={`/transactions/${item.decision_id}`}
                    title={item.customer_id}
                    // Stretched, so the whole row is clickable.
                    className="text-link after:absolute after:inset-0 hover:underline"
                  >
                    {item.customer_id}
                  </Link>
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {item.amount_paise === null
                    ? "–"
                    : formatPaise(item.amount_paise)}
                </TableCell>
                <TableCell>
                  <span className="flex items-center gap-1.5">
                    <OutcomeBadge outcome={item.outcome} />
                    {item.type === "payment" &&
                      item.outcome === "challenge" && (
                        <ExtraCheckBadge check={item.extra_check} />
                      )}
                  </span>
                </TableCell>
                <TableCell>
                  {item.verdict ? <VerdictBadge verdict={item.verdict} /> : "–"}
                </TableCell>
              </TableRow>
            )}
          />
        )}
      </QueryView>
    </>
  );
}
