import { DateTime } from "@/components/date-time";
import { ExtraCheckBadge } from "@/components/badges";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { ExtraCheck as Ended } from "@/lib/types";

/** How the extra check of a challenged payment ended, and what that means for the money. */
export function ExtraCheck({ check }: { check: Ended | null }) {
  return (
    <Card className="lg:col-span-2">
      <CardHeader>
        <CardTitle>
          <h2>Extra check</h2>
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-1">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <ExtraCheckBadge check={check} />
          <p>{explain(check)}</p>
        </div>
        {check && (
          <p className="text-sm text-muted-foreground">
            Reported by the client, <DateTime value={check.reported_at} />
          </p>
        )}
      </CardContent>
    </Card>
  );
}

function explain(check: Ended | null) {
  if (check === null)
    return "The client hasn't said how it ended. Until then, the payment counts as sent.";
  if (check.went_ahead) return "The payment went ahead.";
  if (check.result === "passed")
    return "The check was passed, but the customer had stopped their payments by then. The payment didn't go ahead.";
  return "The payment didn't go ahead.";
}
