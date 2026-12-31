import { NoteDialog } from "@/components/note-dialog";
import { api } from "@/lib/api";
import type {
  AccountVerdict,
  DeviceVerdict,
  PaymentVerdict,
} from "@/lib/types";

/** Asks for a note, then saves a verdict on an account, a device or a payment. */
export function ReviewDialog({
  path,
  verdict,
  ...dialog
}: {
  /** The path in the API of what the verdict is on. */
  path: string;
  verdict: AccountVerdict | DeviceVerdict | PaymentVerdict;
  trigger: React.ReactNode;
  title: string;
  description: React.ReactNode;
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
