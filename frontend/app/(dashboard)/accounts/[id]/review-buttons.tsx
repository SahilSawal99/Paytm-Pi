import { ReviewDialog } from "@/components/review-dialog";
import { Button } from "@/components/ui/button";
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
          path={accountPath(id)}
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
          path={accountPath(id)}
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
