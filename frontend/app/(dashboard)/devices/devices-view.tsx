"use client";

import { Search } from "lucide-react";

import { DeviceVerdictBadge } from "@/components/badges";
import { DateTime } from "@/components/date-time";
import { FilterSelect } from "@/components/filter-select";
import { Link } from "@/components/link";
import { PageHeader } from "@/components/page-header";
import { PagedTable } from "@/components/paged-table";
import { QueryView } from "@/components/query-view";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { TableCell, TableHead, TableRow } from "@/components/ui/table";
import { devicePath, formatNumber } from "@/lib/format";
import type { DeviceSummary, Page } from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { useUrlFilters, withQuery } from "@/lib/use-url-filters";

const SHOW = {
  suspect: "Marked or with recent fraud",
  unreviewed: "Recent fraud, not reviewed",
  fraud: "Used for fraud",
  cleared: "Cleared",
  all: "All devices",
};

const EMPTY: Record<string, string> = {
  suspect:
    "No device is marked as used for fraud, and none had fraud in the last 30 days.",
  unreviewed:
    "No device with fraud in the last 30 days is waiting for a review.",
  fraud: "No device is marked as used for fraud.",
  cleared: "No device is cleared at the moment.",
  all: "No devices yet. They appear here as soon as an event comes from them.",
};

export function DevicesView() {
  const filters = useUrlFilters();
  const show = filters.get("show") || "suspect";
  const device = filters.get("device");
  const query = useApi<Page<DeviceSummary>>(
    withQuery("/devices", { show, device, page: filters.get("page") }),
    { live: true, list: true },
  );

  return (
    <>
      <PageHeader
        title="Devices"
        description="The phones and computers that customers use. Those with fraud against the most customers come first."
      />
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <FilterSelect
          label="Show"
          value={show}
          onChange={(value) => filters.update({ show: value })}
          options={SHOW}
        />
        <form
          // A new key refills the box when the address changes, such as with Back.
          key={device}
          role="search"
          className="flex items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            const text = String(
              new FormData(event.currentTarget).get("device"),
            ).trim();
            // A search looks everywhere, so a device isn't missed for having no fraud.
            filters.update(
              text ? { device: text, show: "all" } : { device: "" },
            );
          }}
        >
          <label className="flex flex-col gap-1 text-sm font-medium">
            Device ID starts with
            <Input
              name="device"
              defaultValue={device}
              maxLength={100}
              className="bg-card font-normal"
            />
          </label>
          <Button type="submit" variant="outline">
            <Search aria-hidden="true" />
            Search
          </Button>
        </form>
        {(device || show !== "suspect") && (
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
              <p>{device ? "No devices match these filters." : EMPTY[show]}</p>
            }
            header={
              <TableRow>
                <TableHead>Device</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">Customers</TableHead>
                <TableHead className="text-right">
                  With fraud in 30 days
                </TableHead>
                <TableHead>Last used</TableHead>
              </TableRow>
            }
            row={(item) => (
              <TableRow key={item.device_id} className="relative">
                <TableCell className="max-w-60 truncate">
                  <Link
                    href={devicePath(item.device_id)}
                    title={item.device_id}
                    className="text-link after:absolute after:inset-0 hover:underline"
                  >
                    {item.device_id}
                  </Link>
                </TableCell>
                <TableCell>
                  {item.verdict ? (
                    <DeviceVerdictBadge verdict={item.verdict} />
                  ) : (
                    "–"
                  )}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatNumber(item.customers)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatNumber(item.customers_with_fraud_30d)}
                </TableCell>
                <TableCell>
                  <DateTime value={item.last_used_at} />
                </TableCell>
              </TableRow>
            )}
          />
        )}
      </QueryView>
    </>
  );
}
