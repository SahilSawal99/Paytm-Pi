import { OutcomeBadge, VerdictBadge } from "@/components/badges";
import { DateTime } from "@/components/date-time";
import { ExtraCheck } from "@/components/extra-check";
import { Link } from "@/components/link";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { UsualPayments } from "@/components/usual-payments";
import {
  accountPath,
  devicePath,
  formatPaise,
  formatValue,
} from "@/lib/format";
import { EVENT_TYPES } from "@/lib/labels";
import type { TransactionDetail } from "@/lib/types";
import { withQuery } from "@/lib/use-url-filters";

export function transactionTitle(
  transaction: Pick<TransactionDetail, "type" | "amount_paise">,
) {
  return transaction.amount_paise === null
    ? EVENT_TYPES[transaction.type]
    : `Payment of ${formatPaise(transaction.amount_paise)}`;
}

/** Whether the customer had failed or not answered extra checks when this payment came in. */
export const hadFailedChecks = (transaction: TransactionDetail) =>
  saw(transaction, "checks_not_passed_24h");

const saw = ({ facts }: TransactionDetail, name: string) =>
  facts.some((fact) => fact.name === name && fact.value > 0);

export function TransactionDetails({
  transaction,
}: {
  transaction: TransactionDetail;
}) {
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card className="lg:col-span-2">
        <CardHeader>
          <CardTitle>
            <h2>Why this decision</h2>
          </CardTitle>
        </CardHeader>
        <CardContent>
          {transaction.reasons.length === 0 ? (
            <p className="text-muted-foreground">
              {transaction.latency_ms === null
                ? "This payment is made-up history. No rule has checked it."
                : "No rule matched, so it was allowed."}
            </p>
          ) : (
            <ul className="space-y-3">
              {transaction.reasons.map((reason) => (
                <li
                  key={reason.rule_id}
                  className="flex flex-wrap items-start gap-x-3 gap-y-1"
                >
                  <OutcomeBadge outcome={reason.outcome} />
                  <div className="min-w-0">
                    <p className="font-medium">{reason.rule}</p>
                    <p className="text-sm text-muted-foreground">
                      {reason.message}
                    </p>
                  </div>
                </li>
              ))}
            </ul>
          )}
          <div className="flex flex-wrap gap-x-6 text-sm">
            {(saw(transaction, "fraud_device") ||
              saw(transaction, "others_with_fraud_on_device_30d")) && (
              <Link
                href={devicePath(transaction.device_id)}
                className="mt-3 text-link hover:underline"
              >
                See this device
              </Link>
            )}
            {hadFailedChecks(transaction) && (
              <Link
                href={withQuery("/transactions", {
                  customer: transaction.customer_id,
                  outcome: "challenge",
                })}
                className="mt-3 text-link hover:underline"
              >
                See this customer&apos;s extra checks
              </Link>
            )}
          </div>
        </CardContent>
      </Card>

      {transaction.type === "payment" &&
        transaction.outcome === "challenge" && (
          <ExtraCheck check={transaction.extra_check} />
        )}

      {transaction.usual && (
        <UsualPayments
          usual={transaction.usual}
          ownAccount={transaction.payee_id === transaction.customer_id}
        />
      )}

      {transaction.type === "payment" && <Verdicts transaction={transaction} />}

      <Card>
        <CardHeader>
          <CardTitle>
            <h2>Event</h2>
          </CardTitle>
        </CardHeader>
        <CardContent>
          <Details
            items={{
              Type: EVENT_TYPES[transaction.type],
              Customer: <AccountLink id={transaction.customer_id} />,
              Device: (
                <Link
                  href={devicePath(transaction.device_id)}
                  className="text-link hover:underline"
                >
                  {transaction.device_id}
                </Link>
              ),
              Payee: transaction.payee_id && (
                <AccountLink id={transaction.payee_id} />
              ),
              "Promo code": transaction.promo_code,
              "Login result":
                transaction.login_success === null
                  ? null
                  : transaction.login_success
                    ? "Succeeded"
                    : "Failed",
              "IP address": transaction.ip,
              Happened: <DateTime value={transaction.occurred_at} />,
              Received: <DateTime value={transaction.received_at} />,
              "Decided in":
                transaction.latency_ms === null
                  ? null
                  : `${transaction.latency_ms} ms`,
              "Decision ID": transaction.decision_id,
              "Idempotency key": transaction.idempotency_key,
            }}
          />
        </CardContent>
      </Card>

      {transaction.facts.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>
              <h2>What the rules saw</h2>
            </CardTitle>
          </CardHeader>
          <CardContent>
            <Details
              items={Object.fromEntries(
                transaction.facts.map((fact) => [
                  fact.label,
                  formatValue(fact.value, fact.unit),
                ]),
              )}
            />
          </CardContent>
        </Card>
      )}
    </div>
  );
}

function Verdicts({ transaction }: { transaction: TransactionDetail }) {
  return (
    <Card className="lg:col-span-2">
      <CardHeader>
        <CardTitle>
          <h2>Was it fraud?</h2>
        </CardTitle>
      </CardHeader>
      <CardContent>
        {transaction.reviews.length === 0 ? (
          <p className="text-muted-foreground">
            {transaction.case?.status === "open"
              ? "Nobody has said yet. Approving its case records it as genuine, and rejecting it as fraud."
              : "Nobody has said yet. Mark the payment once you know."}
          </p>
        ) : (
          <ul className="space-y-3">
            {transaction.reviews.map((review) => (
              <li
                key={`${review.created_at} ${review.source}`}
                className="rounded-lg bg-muted p-3 text-sm"
              >
                <VerdictBadge verdict={review.verdict} />
                {review.note && (
                  <p className="mt-1 break-words whitespace-pre-wrap">
                    {review.note}
                  </p>
                )}
                <p className="mt-1 text-muted-foreground">
                  {review.source === "client"
                    ? "Reported by the client"
                    : review.source === "case"
                      ? `${review.reviewed_by} ${review.verdict === "fraud" ? "rejected" : "approved"} its case`
                      : review.reviewed_by}
                  , <DateTime value={review.created_at} />
                </p>
              </li>
            ))}
          </ul>
        )}
        {transaction.verdict === "fraud" && (
          <p className="mt-3 text-sm">
            If this was a stolen account, the thief may have used the same
            device for others.{" "}
            <Link
              href={devicePath(transaction.device_id)}
              className="text-link hover:underline"
            >
              See who else used it
            </Link>
          </p>
        )}
      </CardContent>
    </Card>
  );
}

function AccountLink({ id }: { id: string }) {
  return (
    <Link href={accountPath(id)} className="text-link hover:underline">
      {id}
    </Link>
  );
}

function Details({ items }: { items: Record<string, React.ReactNode> }) {
  return (
    <dl className="divide-y text-sm">
      {Object.entries(items)
        .filter(([, value]) => value !== null)
        .map(([label, value]) => (
          <div key={label} className="flex justify-between gap-4 py-2">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="max-w-2/3 shrink-0 text-right break-words">
              {value}
            </dd>
          </div>
        ))}
    </dl>
  );
}
