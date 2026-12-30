import { DateTime } from "@/components/date-time";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { formatCount, formatNumber, formatPaise } from "@/lib/format";
import type { TransactionDetail } from "@/lib/types";

type Usual = NonNullable<TransactionDetail["usual"]>;

/** The API stops counting here. */
const MOST_COUNTED = 1000;

/** Helps staff judge whether it was really the customer who paid. */
export function UsualPayments({
  usual,
  ownAccount,
}: {
  usual: Usual;
  /** The customer paid themselves. */
  ownAccount: boolean;
}) {
  return (
    <Card className="lg:col-span-2">
      <CardHeader>
        <CardTitle>
          <h2>What is usual for this customer</h2>
        </CardTitle>
        <CardDescription>
          The 90 days end 24 hours before this payment, so that a thief&apos;s
          first payments don&apos;t look usual. The largest leaves out payments
          marked as fraud.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <dl className="grid gap-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
          <Item label="Paid this payee before">
            {ownAccount ? "Their own account" : <PaidBefore usual={usual} />}
          </Item>
          <Item label="Largest payment in 90 days">
            {usual.largest_paise === null
              ? "None"
              : formatPaise(usual.largest_paise)}
          </Item>
          <Item label="This payment, compared with that">
            {compared(usual.times_largest)}
          </Item>
          <Item label="Payments in 90 days">
            {usual.payments >= MOST_COUNTED
              ? `${formatNumber(MOST_COUNTED)} or more`
              : formatNumber(usual.payments)}
          </Item>
        </dl>
      </CardContent>
    </Card>
  );
}

function Item({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="mt-1 font-medium">{children}</dd>
    </div>
  );
}

function PaidBefore({ usual }: { usual: Usual }) {
  if (!usual.payee_first_paid_at) return "Never";
  return (
    <>
      {formatCount(usual.payee_payments, "time")}
      {usual.payee_fraud > 0 && (
        <span className="text-destructive">
          , {formatNumber(usual.payee_fraud)} marked as fraud
        </span>
      )}
      <span className="block font-normal text-muted-foreground">
        First on <DateTime value={usual.payee_first_paid_at} />
      </span>
    </>
  );
}

/** Rounded down by the API, so 1 means up to 1.1 times. */
function compared(times: number | null): string {
  if (times === null) return "Nothing to compare with";
  if (times < 1) return "Smaller";
  if (times === 1) return "About the same";
  return `${formatNumber(times)} times as much`;
}
