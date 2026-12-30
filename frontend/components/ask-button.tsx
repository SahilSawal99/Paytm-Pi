import { ConfirmDialog } from "@/components/confirm-dialog";
import { Button } from "@/components/ui/button";

/** A button in a table that asks first. The dialog's button says the same thing again. */
export function AskButton({
  text,
  about,
  ...dialog
}: {
  text: string;
  /** Whose row it is, for people who can't see that. */
  about: string;
} & Omit<
  React.ComponentProps<typeof ConfirmDialog>,
  "trigger" | "confirmLabel"
>) {
  return (
    <ConfirmDialog
      trigger={
        <Button variant="outline" size="sm" aria-label={`${text}: ${about}`}>
          {text}
        </Button>
      }
      confirmLabel={text}
      {...dialog}
    />
  );
}
