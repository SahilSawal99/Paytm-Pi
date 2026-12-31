"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { DateTime } from "@/components/date-time";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { formatNumber } from "@/lib/format";
import type { CaseDetail } from "@/lib/types";

/**
 * Who is working on an open case, and the button to take it, give it back or take it over. All of
 * these are about all of the customer's open cases.
 */
export function CaseHolder({
  item,
  me,
  noticeId,
}: {
  item: CaseDetail;
  me: string | undefined;
  /** For the buttons that can't be used while someone else has the case. */
  noticeId: string;
}) {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ text: string; holder: string | null }>();
  const holder = item.taken_by;
  const mine = holder !== null && holder === me;
  const several = item.open_cases > 1;
  const count = formatNumber(item.open_cases);
  const these = several ? `this customer's ${count} open cases` : "this case";

  async function send(action: "take" | "give-back", body?: object) {
    try {
      await api(`/cases/${item.id}/${action}`, { method: "POST", body });
    } finally {
      // Also after a failure: someone else may have just taken it.
      await queryClient.invalidateQueries();
    }
  }

  async function takeOrGiveBack() {
    if (busy) return;
    setBusy(true);
    setError(undefined);
    try {
      await (mine ? send("give-back") : send("take", {}));
    } catch (problem) {
      const text =
        problem instanceof Error ? problem.message : "Please try again.";
      setError({ text, holder });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-card px-4 py-3 text-sm ring-1 ring-foreground/10">
      <div className="min-w-0 flex-1 basis-64 space-y-1">
        <p role="status" id={noticeId} className="wrap-anywhere">
          {holder === null ? (
            `Nobody has taken ${these}.`
          ) : (
            <>
              <span className="font-medium">
                {mine ? "You have" : `${holder} has`} {these}
              </span>
              {item.taken_until && (
                <>
                  {" "}
                  until <DateTime value={item.taken_until} timeOnly />
                </>
              )}
              {!mine
                ? ". "
                : several
                  ? ", and any new ones. "
                  : ", and any new ones of this customer. "}
              {mine
                ? "Adding a note gives you more time."
                : several
                  ? "To approve or reject any, take them over first."
                  : "To approve or reject it, take it over first."}
            </>
          )}
        </p>
        {/* Once the page shows that someone else has it, that says enough. */}
        {error && error.holder === holder && (
          <p role="alert" className="text-destructive">
            {error.text}
          </p>
        )}
      </div>
      {holder === null || mine ? (
        <Button
          variant="outline"
          // Not disabled, because then the keyboard would lose its place on the page.
          aria-disabled={busy}
          className="aria-disabled:opacity-50"
          // The second click of a double click would give back what the first one took.
          onClick={(event) => event.detail < 2 && takeOrGiveBack()}
        >
          {mine ? "Give back" : several ? "Take all cases" : "Take this case"}
        </Button>
      ) : (
        <ConfirmDialog
          // Closes when someone else gets it, so nobody takes it from a person they didn't see.
          key={holder}
          trigger={<Button variant="outline">Take over</Button>}
          title={`Take over ${these} from ${holder}?`}
          description={
            several
              ? "They may be working on them right now, so check with them first if you can. They can't approve or reject them any more, and the audit log shows that you took them over."
              : "They may be working on it right now, so check with them first if you can. They can't approve or reject it any more, and the audit log shows that you took it over."
          }
          confirmLabel={several ? "Take over cases" : "Take over case"}
          onConfirm={() => send("take", { take_over_from: holder })}
        />
      )}
    </div>
  );
}
