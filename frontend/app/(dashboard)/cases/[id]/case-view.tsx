"use client";

import { useQueryClient } from "@tanstack/react-query";

import { CaseStatusBadge, OutcomeBadge } from "@/components/badges";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { DateTime } from "@/components/date-time";
import { PageHeader } from "@/components/page-header";
import { QueryView } from "@/components/query-view";
import {
  TransactionDetails,
  transactionTitle,
} from "@/components/transaction-details";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { CASE_STATUSES } from "@/lib/labels";
import type { CaseDetail } from "@/lib/types";
import { useApi } from "@/lib/use-api";

import { CaseNotes } from "./case-notes";

export function CaseView({ id }: { id: string }) {
  const queryClient = useQueryClient();
  const query = useApi<CaseDetail>(`/cases/${encodeURIComponent(id)}`, {
    live: true,
  });
  const item = query.data;

  async function resolve(action: "approve" | "reject") {
    try {
      await api(`/cases/${id}/${action}`, { method: "POST" });
    } finally {
      // Also after a failure: someone else may have just resolved it.
      await queryClient.invalidateQueries();
    }
  }

  return (
    <>
      <PageHeader
        back={{ href: "/cases", label: "Cases" }}
        title={
          item ? (
            <>
              {transactionTitle(item.transaction)}
              <OutcomeBadge outcome={item.transaction.outcome} />
              <CaseStatusBadge status={item.status} />
            </>
          ) : (
            "Case"
          )
        }
        description={
          item?.resolved_at && (
            <>
              {CASE_STATUSES[item.status]} by {item.resolved_by} on{" "}
              <DateTime value={item.resolved_at} />
            </>
          )
        }
      >
        {item?.status === "open" && (
          <div className="flex gap-3">
            <ConfirmDialog
              trigger={
                <Button size="lg" variant="outline">
                  Reject
                </Button>
              }
              title="Reject this payment?"
              description="This records the payment as fraud and closes the case. You can't undo it. The result stays in RiskShield and isn't sent to the payment system."
              confirmLabel="Reject payment"
              onConfirm={() => resolve("reject")}
            />
            <ConfirmDialog
              trigger={<Button size="lg">Approve</Button>}
              title="Approve this payment?"
              description="This records the payment as genuine and closes the case. You can't undo it. The result stays in RiskShield and isn't sent to the payment system."
              confirmLabel="Approve payment"
              onConfirm={() => resolve("approve")}
            />
          </div>
        )}
      </PageHeader>
      <QueryView query={query} notFound="This case doesn't exist.">
        {(data) => (
          <div className="space-y-4">
            <TransactionDetails transaction={data.transaction} />
            <CaseNotes caseId={data.id} notes={data.notes} />
          </div>
        )}
      </QueryView>
    </>
  );
}
