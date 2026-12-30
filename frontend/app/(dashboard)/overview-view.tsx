"use client";

import Link from "next/link";

import { FilterSelect } from "@/components/filter-select";
import { PageHeader } from "@/components/page-header";
import { QueryView } from "@/components/query-view";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { formatNumber, formatPaise, formatPercent } from "@/lib/format";
import { TIME_RANGES } from "@/lib/labels";
import type { Overview } from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { useUrlFilters, withQuery } from "@/lib/use-url-filters";

const GRID = "grid gap-4 sm:grid-cols-2 xl:grid-cols-4";

export function OverviewView() {
  const filters = useUrlFilters();
  const range = filters.get("range") || "24h";
  const query = useApi<Overview>(withQuery("/overview", { range }), {
    live: true,
    list: true,
  });

  return (
    <>
      <PageHeader title="Overview">
        <FilterSelect
          label="Time range"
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
        {(data) => (
          <>
            <div className={GRID}>
              <Stat label="Total events" value={formatNumber(data.total_events)}>
                {formatNumber(data.payments)} of them payments
              </Stat>
              <Stat
                label="Approval rate"
                value={
                  data.approval_rate === null
                    ? "–"
                    : formatPercent(data.approval_rate)
                }
              >
                {data.approval_rate === null
                  ? "No payments in this period"
                  : `${formatNumber(data.allowed_payments)} payments allowed straight away`}
              </Stat>
              <Stat
                label="Blocked amount"
                value={formatPaise(data.blocked_amount_paise)}
              >
                Payments blocked by a rule
              </Stat>
              <Stat label="Open cases" value={formatNumber(data.open_cases)}>
                From any time.{" "}
                <Link href="/cases" className="text-link hover:underline">
                  Review cases
                </Link>
              </Stat>
            </div>
            {data.total_events === 0 && (
              <p className="mt-6 text-muted-foreground">
                No events in this period. They appear here as soon as one is
                sent to <code>POST /v1/decisions</code>.
              </p>
            )}
          </>
        )}
      </QueryView>
    </>
  );
}

function Stat({
  label,
  value,
  children,
}: {
  label: string;
  value: string;
  children: React.ReactNode;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2 className="text-sm font-medium text-muted-foreground">{label}</h2>
        </CardTitle>
      </CardHeader>
      <CardContent>
        <p className="text-3xl font-semibold break-words">{value}</p>
        <p className="mt-1 text-sm text-muted-foreground">{children}</p>
      </CardContent>
    </Card>
  );
}
