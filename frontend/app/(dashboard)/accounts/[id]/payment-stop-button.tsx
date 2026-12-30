"use client";

import { useQueryClient } from "@tanstack/react-query";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { NoteDialog } from "@/components/note-dialog";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { accountPath } from "@/lib/format";

/** Stopping is quick, because it's urgent. Undoing it needs a note about who asked. */
export function PaymentStopButton({
  id,
  stopped,
}: {
  id: string;
  stopped: boolean;
}) {
  const queryClient = useQueryClient();

  if (stopped) {
    return (
      <NoteDialog
        trigger={
          <Button size="lg" variant="outline">
            Allow payments again
          </Button>
        }
        title="Allow this customer's payments again?"
        description="First make sure it's really the customer who is asking, such as by calling the number you already have. A thief who has their phone could ask too."
        label="How did you check? This is kept in the history."
        confirmLabel="Allow payments"
        onSave={(note) =>
          api(`${accountPath(id)}/allow-payments`, {
            method: "POST",
            body: { note },
          })
        }
      />
    );
  }
  return (
    <ConfirmDialog
      trigger={
        <Button size="lg" variant="outline">
          Stop payments
        </Button>
      }
      title="Stop all of this customer's payments?"
      description="Every payment they make is blocked from now on, until staff allow them again. Money coming in and logins still work. Payments that already went through can't be called back."
      confirmLabel="Stop all payments"
      onConfirm={async () => {
        try {
          await api(`${accountPath(id)}/stop-payments`, { method: "POST" });
        } finally {
          // Also after a failure: the customer may have just stopped them in their app.
          await queryClient.invalidateQueries();
        }
      }}
    />
  );
}
