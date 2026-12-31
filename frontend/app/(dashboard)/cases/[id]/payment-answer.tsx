import { Check, Clock, X } from "lucide-react";

import { DateTime } from "@/components/date-time";
import { Link } from "@/components/link";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { CaseDetail } from "@/lib/types";

/** What the payment system heard about a held payment, once nobody can decide on it any more. */
export function PaymentAnswer({ item }: { item: CaseDetail }) {
  const [Icon, label] =
    item.go_ahead === null
      ? [Clock, "Not asked yet"]
      : item.go_ahead
        ? [Check, "Go ahead"]
        : [X, "Don't send"];
  const { decision_id, verdict } = item.transaction;
  const paymentPage = (
    <Link
      href={`/transactions/${decision_id}`}
      className="text-link hover:underline"
    >
      the payment&apos;s page
    </Link>
  );

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>Answer to the payment system</h2>
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-1">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <Badge variant="outline" className="gap-1 bg-card">
            <Icon aria-hidden="true" />
            {label}
          </Badge>
          <p>{explain(item)}</p>
        </div>
        {item.answered_at && (
          <p className="text-sm text-muted-foreground">
            It first asked on <DateTime value={item.answered_at} />
          </p>
        )}
        {item.status === "approved" && item.go_ahead === null && (
          <p className="text-sm">
            If this was a mistake, mark the payment as fraud on {paymentPage}{" "}
            before then.
          </p>
        )}
        {item.status === "expired" && verdict === null && (
          <p className="text-sm">
            Nobody has said whether it was fraud. Once you know, mark it on{" "}
            {paymentPage}.
          </p>
        )}
      </CardContent>
    </Card>
  );
}

function explain({ status, go_ahead }: CaseDetail) {
  if (go_ahead) return "It was told that it can send the money.";
  if (go_ahead === false)
    return status === "approved"
      ? "It was told not to send the money. After the approval, the customer stopped their payments or the payment was marked as fraud."
      : "It was told not to send the money.";
  return status === "approved"
    ? "Once it asks, it can send the money."
    : "Once it asks, it will be told not to send the money.";
}
