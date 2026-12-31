"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

/** Asks for a note before saving. The note is required. */
export function NoteDialog({
  label,
  onSave,
  ...dialog
}: {
  /** What to write in the note. */
  label: string;
  onSave: (note: string) => Promise<unknown>;
  trigger: React.ReactNode;
  title: string;
  description: React.ReactNode;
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
        await onSave(note);
        setNote("");
        await queryClient.invalidateQueries();
      }}
    >
      <div className="space-y-2">
        <Label htmlFor={noteId}>{label}</Label>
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
