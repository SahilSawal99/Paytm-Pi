"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { accountPath } from "@/lib/format";
import type { AccountVerdict } from "@/lib/types";

export function ReviewButtons({
  id,
  verdict,
}: {
  id: string;
  verdict: AccountVerdict | null;
}) {
  return (
    <div className="flex gap-3">
      {verdict !== "cleared" && (
        <ReviewDialog
          id={id}
          verdict="cleared"
          trigger={
            <Button size="lg" variant="outline">
              Clear
            </Button>
          }
          title="Clear this account?"
          description="For 30 days, the “Money passed on quickly” rule leaves its payments alone. If it was marked as a mule, that ends now."
          confirmLabel="Clear account"
        />
      )}
      {verdict !== "mule" && (
        <ReviewDialog
          id={id}
          verdict="mule"
          trigger={<Button size="lg">Mark as mule</Button>}
          title="Mark this account as a mule?"
          description="Every payment from it or to it is blocked from now on, while the “Confirmed mule” rule is on. You can clear the account later."
          confirmLabel="Mark account"
        />
      )}
    </div>
  );
}

function ReviewDialog({
  id,
  verdict,
  ...dialog
}: {
  id: string;
  verdict: AccountVerdict;
  trigger: React.ReactNode;
  title: string;
  description: string;
  confirmLabel: string;
}) {
  const queryClient = useQueryClient();
  const noteId = useId();
  const [note, setNote] = useState("");

  return (
    <ConfirmDialog
      {...dialog}
      ready={note.trim() !== ""}
      onConfirm={async () => {
        await api(`${accountPath(id)}/review`, {
          method: "POST",
          body: { verdict, note },
        });
        setNote("");
        await queryClient.invalidateQueries();
      }}
    >
      <div className="space-y-2">
        <Label htmlFor={noteId}>Why? This is kept with the review.</Label>
        <Textarea
          id={noteId}
          value={note}
          maxLength={2000}
          onChange={(event) => setNote(event.target.value)}
        />
      </div>
    </ConfirmDialog>
  );
}
