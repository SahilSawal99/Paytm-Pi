"use client";

import Link from "next/link";

import { CaseStatusBadge, OutcomeBadge } from "@/components/badges";
import { PageHeader } from "@/components/page-header";
import { QueryView } from "@/components/query-view";
import {
  TransactionDetails,
  transactionTitle,
} from "@/components/transaction-details";
import { Button } from "@/components/ui/button";
import type { TransactionDetail } from "@/lib/types";
import { useApi } from "@/lib/use-api";

export function TransactionView({ id }: { id: string }) {
  const query = useApi<TransactionDetail>(
    `/transactions/${encodeURIComponent(id)}`,
  );
  const transaction = query.data;

  return (
    <>
      <PageHeader
        back={{ href: "/transactions", label: "Transactions" }}
        title={
          transaction ? (
            <>
              {transactionTitle(transaction)}
              <OutcomeBadge outcome={transaction.outcome} />
            </>
          ) : (
            "Transaction"
          )
        }
      >
        {transaction?.case && (
          <div className="flex items-center gap-3">
            <CaseStatusBadge status={transaction.case.status} />
            <Button asChild>
              <Link href={`/cases/${transaction.case.id}`}>Go to case</Link>
            </Button>
          </div>
        )}
      </PageHeader>
      <QueryView query={query} notFound="This transaction doesn't exist.">
        {(data) => <TransactionDetails transaction={data} />}
      </QueryView>
    </>
  );
}
