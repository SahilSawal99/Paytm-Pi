import {
  ExtraCheckBadge,
  OutcomeBadge,
  VerdictBadge,
} from "@/components/badges";
import { DateTime } from "@/components/date-time";
import { Link } from "@/components/link";
import { PagedTable } from "@/components/paged-table";
import { TableCell, TableHead, TableRow } from "@/components/ui/table";
import { formatPaise } from "@/lib/format";
import { EVENT_TYPES } from "@/lib/labels";
import type { Page, TransactionSummary } from "@/lib/types";

/** Events and their decisions. Each row leads to the transaction. */
export function TransactionsTable({
  paymentsOnly,
  ...table
}: {
  data: Page<TransactionSummary>;
  onPage: (page: number) => void;
  empty: React.ReactNode;
  /** Leaves out the type, because it's always the same. */
  paymentsOnly?: boolean;
}) {
  return (
    <PagedTable
      {...table}
      header={
        <TableRow>
          <TableHead>Received</TableHead>
          {!paymentsOnly && <TableHead>Type</TableHead>}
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
          {!paymentsOnly && <TableCell>{EVENT_TYPES[item.type]}</TableCell>}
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
            {item.amount_paise === null ? "–" : formatPaise(item.amount_paise)}
          </TableCell>
          <TableCell>
            <span className="flex items-center gap-1.5">
              <OutcomeBadge outcome={item.outcome} />
              {item.type === "payment" && item.outcome === "challenge" && (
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
  );
}
