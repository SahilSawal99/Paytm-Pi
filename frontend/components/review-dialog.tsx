import { NoteDialog } from "@/components/note-dialog";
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
  return (
    <NoteDialog
      {...dialog}
      label="Why? This is kept with the review."
      onSave={(note) =>
        api(`${path}/review`, { method: "POST", body: { verdict, note } })
      }
    />
  );
}
