"use client";

import {
  CaseStatusBadge,
  OutcomeBadge,
  VerdictBadge,
} from "@/components/badges";
import { Link } from "@/components/link";
import { PageHeader } from "@/components/page-header";
import { QueryView } from "@/components/query-view";
import {
  TransactionDetails,
  transactionTitle,
} from "@/components/transaction-details";
import { Button } from "@/components/ui/button";
import type { TransactionDetail } from "@/lib/types";
import { useApi } from "@/lib/use-api";

import { VerdictButtons } from "./verdict-buttons";

export function TransactionView({ id }: { id: string }) {
  const path = `/transactions/${encodeURIComponent(id)}`;
  const query = useApi<TransactionDetail>(path, { live: true });
  const transaction = query.data;
  const caseIsOpen = transaction?.case?.status === "open";

  return (
    <>
      <PageHeader
        back={{ href: "/transactions", label: "Transactions" }}
        title={
          transaction ? (
            <>
              {transactionTitle(transaction)}
              <OutcomeBadge outcome={transaction.outcome} />
              {transaction.verdict && (
                <VerdictBadge verdict={transaction.verdict} />
              )}
            </>
          ) : (
            "Transaction"
          )
        }
      >
        {transaction?.type === "payment" && (
          <div className="flex flex-wrap items-center gap-3">
            {transaction.case && (
              <>
                <CaseStatusBadge status={transaction.case.status} />
                <Button
                  asChild
                  size="lg"
                  variant={caseIsOpen ? "default" : "outline"}
                >
                  <Link href={`/cases/${transaction.case.id}`}>Go to case</Link>
                </Button>
              </>
            )}
            {!caseIsOpen && <VerdictButtons path={path} />}
          </div>
        )}
      </PageHeader>
      <QueryView query={query} notFound="This transaction doesn't exist.">
        {(data) => <TransactionDetails transaction={data} />}
      </QueryView>
    </>
  );
}
