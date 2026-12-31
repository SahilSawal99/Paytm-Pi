import { DateTime } from "@/components/date-time";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

/** What staff decided about an account or a device, newest first. */
export function Reviews<Verdict extends string>({
  reviews,
  labels,
  empty,
}: {
  reviews: {
    verdict: Verdict;
    note: string;
    reviewed_by: string;
    created_at: string;
    expires_at: string | null;
  }[];
  labels: Record<Verdict, string>;
  empty: string;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>Reviews</h2>
        </CardTitle>
      </CardHeader>
      <CardContent>
        {reviews.length === 0 ? (
          <p className="text-muted-foreground">{empty}</p>
        ) : (
          <ul className="space-y-3">
            {reviews.map((review) => (
              <li
                key={review.created_at}
                className="rounded-lg bg-muted p-3 text-sm"
              >
                <p className="font-medium">
                  {labels[review.verdict]}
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
