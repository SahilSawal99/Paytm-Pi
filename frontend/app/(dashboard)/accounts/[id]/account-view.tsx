"use client";

import Link from "next/link";

import { VerdictBadge } from "@/components/badges";
import { DateTime } from "@/components/date-time";
import { PageHeader } from "@/components/page-header";
import { QueryView } from "@/components/query-view";
import { Stat } from "@/components/stat";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { accountPath, formatNumber, formatPaise, passedOn } from "@/lib/format";
import { ACCOUNT_VERDICTS } from "@/lib/labels";
import type { AccountDetail } from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { withQuery } from "@/lib/use-url-filters";

import { Network } from "./network";
import { ReviewButtons } from "./review-buttons";

export function AccountView({ id }: { id: string }) {
  const query = useApi<AccountDetail>(accountPath(id), { live: true });
  const account = query.data;

  return (
    <>
      <PageHeader
        back={{ href: "/accounts", label: "Accounts" }}
        title={
          account ? (
            <>
              <span className="break-all">{account.account_id}</span>
              {account.verdict && <VerdictBadge verdict={account.verdict} />}
            </>
          ) : (
            "Account"
          )
        }
        description={
          account && (
            <Link
              href={withQuery("/transactions", { customer: id })}
              className="text-link hover:underline"
            >
              See its transactions
            </Link>
          )
        }
      >
        {account && <ReviewButtons id={id} verdict={account.verdict} />}
      </PageHeader>
      <QueryView query={query} notFound="No event has mentioned this account.">
        {(data) => (
          <div className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-3">
              <Stat
                label="Received"
                value={formatPaise(data.received_24h_paise)}
              >
                From {formatNumber(data.senders_24h)}{" "}
                {data.senders_24h === 1 ? "person" : "people"} in 24 hours
              </Stat>
              <Stat label="Sent" value={formatPaise(data.sent_24h_paise)}>
                In 24 hours
              </Stat>
              <Stat label="Passed on" value={passedOn(data)}>
                Sent as a share of received
              </Stat>
            </div>
            <Network id={id} />
            <Reviews reviews={data.reviews} />
          </div>
        )}
      </QueryView>
    </>
  );
}

function Reviews({ reviews }: { reviews: AccountDetail["reviews"] }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>Reviews</h2>
        </CardTitle>
      </CardHeader>
      <CardContent>
        {reviews.length === 0 ? (
          <p className="text-muted-foreground">
            Nobody has reviewed this account yet.
          </p>
        ) : (
          <ul className="space-y-3">
            {reviews.map((review) => (
              <li
                key={review.created_at}
                className="rounded-lg bg-muted p-3 text-sm"
              >
                <p className="font-medium">
                  {ACCOUNT_VERDICTS[review.verdict]}
                  {review.expires_at && (
                    <>
                      {" "}
                      until <DateTime value={review.expires_at} />
                    </>
                  )}
                </p>
                <p className="break-words whitespace-pre-wrap">{review.note}</p>
                <p className="mt-1 text-muted-foreground">
                  {review.reviewed_by}, <DateTime value={review.created_at} />
                </p>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
