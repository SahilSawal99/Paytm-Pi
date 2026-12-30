"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import type { AccountVerdict, PaymentVerdict } from "@/lib/types";

/** Asks for a note, then saves a verdict on an account or a payment. */
export function ReviewDialog({
  path,
  verdict,
  ...dialog
}: {
  /** The account's or payment's path in the API. */
  path: string;
  verdict: AccountVerdict | PaymentVerdict;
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
        await api(`${path}/review`, {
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
