import { ReviewDialog } from "@/components/review-dialog";
import { Button } from "@/components/ui/button";

/**
 * Both are always here, whatever the verdict is now. Staff can confirm what a client
 * reported, and a report that arrives while someone writes a note doesn't close the dialog.
 */
export function VerdictButtons({ path }: { path: string }) {
  return (
    <>
      <ReviewDialog
        path={path}
        verdict="genuine"
        trigger={
          <Button size="lg" variant="outline">
            Mark as genuine
          </Button>
        }
        title="Mark this payment as genuine?"
        description="This records how the payment turned out. It doesn't change the decision or the money. You can mark it again later."
        confirmLabel="Save as genuine"
      />
      <ReviewDialog
        path={path}
        verdict="fraud"
        trigger={<Button size="lg">Mark as fraud</Button>}
        title="Mark this payment as fraud?"
        description="This records how the payment turned out. It doesn't change the decision, bring the money back or stop later payments. It will no longer count as usual for this customer. You can mark it again later."
        confirmLabel="Save as fraud"
      />
    </>
  );
}
