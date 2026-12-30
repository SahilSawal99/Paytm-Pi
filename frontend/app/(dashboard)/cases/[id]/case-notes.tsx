"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { DateTime } from "@/components/date-time";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import type { CaseDetail } from "@/lib/types";

export function CaseNotes({
  caseId,
  notes,
}: {
  caseId: string;
  notes: CaseDetail["notes"];
}) {
  const queryClient = useQueryClient();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function addNote(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api(`/cases/${caseId}/notes`, {
        method: "POST",
        body: { body: text },
      });
      setText("");
      await queryClient.invalidateQueries();
    } catch (problem) {
      setError(
        problem instanceof Error ? problem.message : "Please try again.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>Notes</h2>
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        {notes.length === 0 ? (
          <p className="text-sm text-muted-foreground">No notes yet.</p>
        ) : (
          <ul className="space-y-3">
            {notes.map((note) => (
              <li key={note.id} className="rounded-lg bg-muted p-3 text-sm">
                <p className="break-words whitespace-pre-wrap">{note.body}</p>
                <p className="mt-1 text-muted-foreground">
                  {note.author}, <DateTime value={note.created_at} />
                </p>
              </li>
            ))}
          </ul>
        )}
        <form onSubmit={addNote} className="space-y-2">
          <Label htmlFor="note">Add a note</Label>
          <Textarea
            id="note"
            value={text}
            maxLength={2000}
            onChange={(event) => setText(event.target.value)}
          />
          {error && (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          )}
          <Button
            type="submit"
            variant="secondary"
            disabled={busy || !text.trim()}
          >
            {busy ? "Saving…" : "Add note"}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}
