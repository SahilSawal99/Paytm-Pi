"use client";

import { Search } from "lucide-react";

import { PaymentsStoppedBadge, VerdictBadge } from "@/components/badges";
import { FilterSelect } from "@/components/filter-select";
import { Link } from "@/components/link";
import { PageHeader } from "@/components/page-header";
import { PagedTable } from "@/components/paged-table";
import { QueryView } from "@/components/query-view";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { TableCell, TableHead, TableRow } from "@/components/ui/table";
import { accountPath, formatNumber, formatPaise, passedOn } from "@/lib/format";
import type { AccountSummary, Page } from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { useUrlFilters, withQuery } from "@/lib/use-url-filters";

const SHOW = {
  active: "Paid in the last 24 hours",
  mule: "Confirmed mules",
  cleared: "Cleared",
  stopped: "Payments stopped",
  all: "All accounts",
};

const EMPTY: Record<string, string> = {
  active: "No account has been paid in the last 24 hours.",
  mule: "No account is marked as a mule.",
  cleared: "No account is cleared at the moment.",
  stopped: "No customer's payments are stopped at the moment.",
  all: "No accounts yet. They appear here as soon as an event mentions them.",
};

export function AccountsView() {
  const filters = useUrlFilters();
  const show = filters.get("show") || "active";
  const account = filters.get("account");
  const query = useApi<Page<AccountSummary>>(
    withQuery("/accounts", { show, account, page: filters.get("page") }),
    { live: true, list: true },
  );

  return (
    <>
      <PageHeader
        title="Accounts"
        description="Money in and out over the last 24 hours. Accounts paid by the most people come first."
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
          key={account}
          role="search"
          className="flex items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            const text = String(
              new FormData(event.currentTarget).get("account"),
            ).trim();
            // A search looks everywhere, so an account isn't missed for being quiet today.
            filters.update(
              text ? { account: text, show: "all" } : { account: "" },
            );
          }}
        >
          <label className="flex flex-col gap-1 text-sm font-medium">
            Account ID starts with
            <Input
              name="account"
              defaultValue={account}
              maxLength={100}
              className="bg-card font-normal"
            />
          </label>
          <Button type="submit" variant="outline">
            <Search aria-hidden="true" />
            Search
          </Button>
        </form>
        {(account || show !== "active") && (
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
              <p>
                {account ? "No accounts match these filters." : EMPTY[show]}
              </p>
            }
            header={
              <TableRow>
                <TableHead>Account</TableHead>
                <TableHead className="text-right">Paid by</TableHead>
                <TableHead className="text-right">Received</TableHead>
                <TableHead className="text-right">Sent</TableHead>
                <TableHead className="text-right">Passed on</TableHead>
                <TableHead>Status</TableHead>
              </TableRow>
            }
            row={(item) => (
              <TableRow key={item.account_id} className="relative">
                <TableCell className="max-w-60 truncate">
                  <Link
                    href={accountPath(item.account_id)}
                    title={item.account_id}
                    className="text-link after:absolute after:inset-0 hover:underline"
                  >
                    {item.account_id}
                  </Link>
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatNumber(item.senders_24h)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatPaise(item.received_24h_paise)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatPaise(item.sent_24h_paise)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {passedOn(item)}
                </TableCell>
                <TableCell>
                  <div className="flex gap-1">
                    {item.payments_stopped && <PaymentsStoppedBadge />}
                    {item.verdict && <VerdictBadge verdict={item.verdict} />}
                    {!item.payments_stopped && !item.verdict && "–"}
                  </div>
                </TableCell>
              </TableRow>
            )}
          />
        )}
      </QueryView>
    </>
  );
}
