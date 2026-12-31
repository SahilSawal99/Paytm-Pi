"use client";

import { useQueryClient } from "@tanstack/react-query";
import { OctagonPause } from "lucide-react";

import { CaseStatusBadge, OutcomeBadge } from "@/components/badges";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { DateTime } from "@/components/date-time";
import { Link } from "@/components/link";
import { PageHeader } from "@/components/page-header";
import { QueryView } from "@/components/query-view";
import {
  hadFailedChecks,
  TransactionDetails,
  transactionTitle,
} from "@/components/transaction-details";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { accountPath } from "@/lib/format";
import { CASE_STATUSES } from "@/lib/labels";
import type { CaseDetail } from "@/lib/types";
import { useApi } from "@/lib/use-api";

import { CaseHolder } from "./case-holder";
import { CaseNotes } from "./case-notes";

const STOPPED_NOTICE = "payments-stopped";
const HOLDER_NOTICE = "case-holder";

export function CaseView({ id, me }: { id: string; me: string | undefined }) {
  const queryClient = useQueryClient();
  const query = useApi<CaseDetail>(`/cases/${encodeURIComponent(id)}`, {
    live: true,
  });
  const item = query.data;
  const theirs = Boolean(item?.taken_by) && item?.taken_by !== me;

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
                <Button
                  size="lg"
                  variant="outline"
                  disabled={theirs}
                  aria-describedby={theirs ? HOLDER_NOTICE : undefined}
                >
                  Reject
                </Button>
              }
              title="Reject this payment?"
              description="This records the payment as fraud and closes the case. You can't undo it. The result stays in RiskShield and isn't sent to the payment system."
              confirmLabel="Reject payment"
              onConfirm={() => resolve("reject")}
            />
            <ConfirmDialog
              trigger={
                <Button
                  size="lg"
                  disabled={theirs || item.payments_stopped}
                  aria-describedby={
                    theirs
                      ? HOLDER_NOTICE
                      : item.payments_stopped
                        ? STOPPED_NOTICE
                        : undefined
                  }
                >
                  Approve
                </Button>
              }
              title="Approve this payment?"
              description={`${
                hadFailedChecks(item.transaction)
                  ? "First make sure it's really the customer, because the extra checks they didn't pass will no longer count. "
                  : ""
              }This records the payment as genuine and closes the case, and the payee no longer counts as new to this customer. You can't undo it. The result stays in RiskShield and isn't sent to the payment system.`}
              confirmLabel="Approve payment"
              onConfirm={() => resolve("approve")}
            />
          </div>
        )}
      </PageHeader>
      <QueryView query={query} notFound="This case doesn't exist.">
        {(data) => (
          <div className="space-y-4">
            {data.status === "open" && (
              <CaseHolder item={data} me={me} noticeId={HOLDER_NOTICE} />
            )}
            {data.status === "open" && data.payments_stopped && (
              <Alert role="status">
                <OctagonPause aria-hidden="true" />
                <AlertTitle id={STOPPED_NOTICE}>
                  This customer&apos;s payments are stopped, so this one
                  can&apos;t be approved.
                </AlertTitle>
                <AlertDescription>
                  You can reject it now, or wait until payments are allowed
                  again on{" "}
                  <Link href={accountPath(data.transaction.customer_id)}>
                    the customer&apos;s account page
                  </Link>
                  .
                </AlertDescription>
              </Alert>
            )}
            <TransactionDetails transaction={data.transaction} />
            <CaseNotes caseId={data.id} notes={data.notes} />
          </div>
        )}
      </QueryView>
    </>
  );
}
