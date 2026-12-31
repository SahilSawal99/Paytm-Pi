import { ReviewDialog } from "@/components/review-dialog";
import { Button } from "@/components/ui/button";
import { devicePath, formatCount } from "@/lib/format";
import type { DeviceDetail } from "@/lib/types";

export function ReviewButtons({ device }: { device: DeviceDetail }) {
  const path = devicePath(device.device_id);
  return (
    <div className="flex flex-wrap gap-3">
      {device.verdict !== "cleared" && (
        <ReviewDialog
          path={path}
          verdict="cleared"
          trigger={
            <Button size="lg" variant="outline">
              Clear
            </Button>
          }
          title="Clear this device?"
          description="For 30 days, the rules about fraud on a device leave its payments alone, even if there is new fraud. If it was marked as used for fraud, that ends now."
          confirmLabel="Clear device"
        />
      )}
      {device.verdict !== "fraud" && (
        <ReviewDialog
          path={path}
          verdict="fraud"
          trigger={<Button size="lg">Mark as used for fraud</Button>}
          title="Mark this device as used for fraud?"
          description={
            <>
              {device.long_time_customers > 0 && (
                <strong className="mb-2 block font-medium text-foreground">
                  {ownPhoneWarning(device.long_time_customers)}
                </strong>
              )}
              Every payment from it is blocked from now on, whoever makes it,
              while the “Device used for fraud” rule is on. You can clear the
              device later.
            </>
          }
          confirmLabel="Mark device"
        />
      )}
    </div>
  );
}

function ownPhoneWarning(customers: number): string {
  return customers === 1
    ? "1 customer has used this device for more than 30 days. It may be their own phone, and then marking it blocks them too."
    : `${formatCount(customers, "customer")} have used this device for more than 30 days. It may be their own, and then marking it blocks them too.`;
}
