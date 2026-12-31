"use client";

import { DateTime } from "@/components/date-time";
import { FilterSelect } from "@/components/filter-select";
import { Link } from "@/components/link";
import { PageHeader } from "@/components/page-header";
import { PagedTable } from "@/components/paged-table";
import { QueryView } from "@/components/query-view";
import { TableCell, TableHead, TableRow } from "@/components/ui/table";
import type { AuditEntry, Page, RuleFields } from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { useUrlFilters, withQuery } from "@/lib/use-url-filters";

import { describeEntry } from "./describe-entry";

const CATEGORIES = {
  login: "Sign-ins",
  password: "Password changes",
  staff: "Staff changes",
  key: "API key changes",
  rule: "Rule changes",
  case: "Case actions",
  account: "Account actions",
  device: "Device actions",
  payment: "Payment verdicts",
};

export function AuditView() {
  const filters = useUrlFilters();
  const category = filters.get("category");
  const query = useApi<Page<AuditEntry>>(
    withQuery("/audit-log", { category, page: filters.get("page") }),
    { list: true },
  );

  const facts = useApi<RuleFields>("/rule-fields");

  return (
    <>
      <PageHeader
        title="Audit log"
        description="Who did what, newest first. Entries can't be changed or deleted."
      />
      <div className="mb-4">
        <FilterSelect
          label="Show"
          value={category}
          onChange={(value) => filters.update({ category: value })}
          options={CATEGORIES}
          all="Everything"
        />
      </div>
      <QueryView query={query}>
        {(data) => (
          <PagedTable
            data={data}
            onPage={(page) => filters.update({ page: String(page) })}
            empty={<p>Nothing recorded yet.</p>}
            header={
              <TableRow>
                <TableHead>Time</TableHead>
                <TableHead>Who</TableHead>
                <TableHead>What</TableHead>
                <TableHead>IP address</TableHead>
              </TableRow>
            }
            row={(entry) => {
              const { text, href } = describeEntry(entry, facts.data?.fields);
              return (
                <TableRow key={entry.id}>
                  <TableCell>
                    <DateTime value={entry.created_at} />
                  </TableCell>
                  <TableCell>{entry.actor ?? "Not signed in"}</TableCell>
                  <TableCell className="min-w-64 whitespace-normal">
                    {href ? (
                      <Link href={href} className="text-link hover:underline">
                        {text}
                      </Link>
                    ) : (
                      text
                    )}
                  </TableCell>
                  <TableCell>{entry.ip ?? "–"}</TableCell>
                </TableRow>
              );
            }}
          />
        )}
      </QueryView>
    </>
  );
}
