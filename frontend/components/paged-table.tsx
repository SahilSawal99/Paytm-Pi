"use client";

import { Message } from "@/components/query-view";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableHeader } from "@/components/ui/table";
import { formatNumber } from "@/lib/format";
import type { Page } from "@/lib/types";

/** A table with its empty state and page buttons. */
export function PagedTable<T>({
  data,
  header,
  row,
  empty,
  onPage,
}: {
  data: Page<T>;
  header: React.ReactNode;
  row: (item: T) => React.ReactNode;
  empty: React.ReactNode;
  onPage: (page: number) => void;
}) {
  if (data.total === 0) return <Message>{empty}</Message>;

  const pages = Math.ceil(data.total / data.page_size);
  if (data.items.length === 0) {
    return (
      <Message>
        <p>There&apos;s nothing on page {formatNumber(data.page)}.</p>
        <Button onClick={() => onPage(1)}>Go to the first page</Button>
      </Message>
    );
  }

  const first = (data.page - 1) * data.page_size + 1;
  const last = first + data.items.length - 1;
  return (
    <>
      <div className="overflow-hidden rounded-xl border bg-card">
        <Table>
          <TableHeader className="bg-muted">{header}</TableHeader>
          <TableBody>{data.items.map(row)}</TableBody>
        </Table>
      </div>
      <nav
        aria-label="Pages"
        className="mt-4 flex flex-wrap items-center justify-between gap-3 text-sm"
      >
        <p className="text-muted-foreground">
          {formatNumber(first)}–{formatNumber(last)} of{" "}
          {formatNumber(data.total)}
        </p>
        <div className="flex items-center gap-3">
          <Button
            variant="outline"
            disabled={data.page <= 1}
            onClick={() => onPage(data.page - 1)}
          >
            Previous
          </Button>
          <span>
            Page {formatNumber(data.page)} of {formatNumber(pages)}
          </span>
          <Button
            variant="outline"
            disabled={data.page >= pages}
            onClick={() => onPage(data.page + 1)}
          >
            Next
          </Button>
        </div>
      </nav>
    </>
  );
}
