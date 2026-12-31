"use client";

import {
  keepPreviousData,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from "@tanstack/react-query";
import { TriangleAlert } from "lucide-react";
import { useState } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { DateTime } from "@/components/date-time";
import { FilterSelect } from "@/components/filter-select";
import { NoteDialog } from "@/components/note-dialog";
import { QueryView } from "@/components/query-view";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { api, type ApiError } from "@/lib/api";
import { describeLogic, describeRuleChange } from "@/lib/describe-rule";
import { shortName } from "@/lib/format";
import { TIME_RANGES } from "@/lib/labels";
import type {
  RuleChange,
  RuleChangeStatus,
  RuleField,
  RuleTestResult,
} from "@/lib/types";

import { MAX_REASON } from "./reason-fields";
import { TestResult } from "./rule-test-result";

export const isOpen = ({ status }: RuleChange) =>
  status === "waiting" || status === "unapproved";

/** The rules themselves can still be used without it. */
export function ChangesProblem({
  query,
}: {
  query: UseQueryResult<RuleChange[], ApiError>;
}) {
  if (!query.isError) return null;
  return (
    <Alert variant="destructive" className="mb-4 max-w-3xl">
      <AlertDescription className="flex flex-wrap items-center gap-3">
        Couldn&apos;t load which changes wait for approval.{" "}
        {query.error.message}
        <Button
          size="sm"
          variant="outline"
          onClick={() => query.refetch()}
          disabled={query.isFetching}
        >
          {query.isFetching ? "Trying…" : "Try again"}
        </Button>
      </AlertDescription>
    </Alert>
  );
}

/** What another admin still has to decide on, and the answer to what you asked last. */
export function OpenChanges({
  changes,
  changedAt,
  fields,
  canEdit,
}: {
  /** Open ones first, and then the newest. */
  changes: RuleChange[];
  /** When the rule last changed. */
  changedAt: string;
  fields: RuleField[];
  canEdit: boolean;
}) {
  const latest = changes.at(0);
  // Once the rule has changed, an older answer is no longer news.
  const answer =
    latest?.mine &&
    latest.closed_at &&
    ["rejected", "expired"].includes(latest.status) &&
    new Date(latest.closed_at) > new Date(changedAt)
      ? latest
      : null;
  return (
    <>
      {answer && (
        <Alert className="max-w-3xl">
          <AlertDescription>
            {answer.status === "rejected" ? (
              <>
                {shortName(answer.decided_by ?? "")} rejected the change you
                asked for: “{answer.note}”
              </>
            ) : (
              "Nobody decided on the change you asked for within 7 days. You can ask for it again."
            )}
          </AlertDescription>
        </Alert>
      )}
      {changes.filter(isOpen).map((change) => (
        <OpenChange
          key={change.id}
          change={change}
          fields={fields}
          canEdit={canEdit}
        />
      ))}
    </>
  );
}

function OpenChange({
  change,
  fields,
  canEdit,
}: {
  change: RuleChange;
  fields: RuleField[];
  canEdit: boolean;
}) {
  const queryClient = useQueryClient();
  const waits = change.status === "waiting";

  const refresh = () => queryClient.invalidateQueries();
  const send = (what: string, body?: unknown) =>
    api(`/rule-changes/${change.id}/${what}`, { method: "POST", body });
  // If someone else was first, the dialog says so, and closing it shows what they did.
  const onCancel = () => void refresh();

  return (
    <Card className="max-w-3xl">
      <CardHeader>
        <CardTitle>
          <h2>
            {waits
              ? "A change waits for approval"
              : `Version ${change.applied_version} counts without approval`}
          </h2>
        </CardTitle>
        <CardDescription>
          {waits
            ? "Until another admin approves it, the rule stays as it is."
            : "It was applied at once. Another admin still has to look at it."}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-[8rem_1fr]">
          <Detail label={waits ? "Asked by" : "Changed by"}>
            <span title={change.asked_by}>{shortName(change.asked_by)}</span>,{" "}
            <DateTime value={change.created_at} />
          </Detail>
          <Detail label="Reason">{change.reason}</Detail>
          <Detail label={waits ? "What changes" : "What changed"}>
            <Lines change={change} fields={fields} />
          </Detail>
          {change.before.enabled !== change.after.enabled && (
            <Detail label="What it does">
              <ul>
                {describeLogic(change.after, fields).map((line, place) => (
                  <li key={place}>{line}</li>
                ))}
              </ul>
            </Detail>
          )}
          {change.waits_until && (
            <Detail label="Waits until">
              <DateTime value={change.waits_until} />
            </Detail>
          )}
        </dl>

        {waits && <Effect change={change} />}

        {change.maybe_one_person && (
          <Warning>
            If you approve this, the history will say that one person may have
            used both accounts. In the last 30 days, one of you gave the other
            access, or the same admin gave it to both of you.
          </Warning>
        )}

        {canEdit &&
          (change.mine ? (
            waits && (
              <ConfirmDialog
                trigger={<Button variant="outline">Withdraw</Button>}
                title="Withdraw this change?"
                description="Nobody can approve it any more. You can ask for it again."
                confirmLabel="Withdraw"
                onCancel={onCancel}
                onConfirm={async () => {
                  await send("withdraw");
                  await refresh();
                }}
              />
            )
          ) : (
            <div className="flex gap-3">
              {waits && (
                <NoteDialog
                  trigger={<Button variant="outline">Reject</Button>}
                  title="Reject this change?"
                  description="The rule stays as it is. The person who asked sees your reason."
                  label="Reason"
                  maxLength={MAX_REASON}
                  confirmLabel="Reject change"
                  onCancel={onCancel}
                  onSave={(reason) =>
                    // It's kept as one line.
                    send("reject", { reason: reason.replace(/\s+/g, " ") })
                  }
                />
              )}
              <ConfirmDialog
                trigger={<Button>Approve</Button>}
                title="Approve this change?"
                description={
                  waits
                    ? "It counts from the next event. Past decisions stay as they are."
                    : "It counts already, so nothing changes. The history will show that you approved it."
                }
                confirmLabel="Approve change"
                onCancel={onCancel}
                onConfirm={async () => {
                  await send("approve");
                  await refresh();
                }}
              />
            </div>
          ))}
      </CardContent>
    </Card>
  );
}

/** The same calculation as testing a rule, for the change as it was asked for. */
function Effect({ change }: { change: RuleChange }) {
  const [range, setRange] = useState("7d");
  const { event_type, condition, outcome, enabled } = change.after;
  const query = useQuery<RuleTestResult, ApiError>({
    queryKey: ["/rules/test", change.id, range],
    queryFn: ({ signal }) =>
      api("/rules/test", {
        method: "POST",
        signal,
        body: {
          event_type,
          condition,
          outcome,
          enabled,
          rule_id: change.rule_id,
          range,
        },
      }),
    placeholderData: keepPreviousData,
    // It takes a while, and a few more payments don't make a difference. So approving the change
    // doesn't wait for it to be calculated again either.
    staleTime: "static",
  });
  return (
    <section
      aria-label="Effect on past events"
      className="space-y-5 rounded-lg border p-4"
    >
      <div className="space-y-3">
        <h3 className="text-sm font-medium">
          {enabled
            ? "What the rule would have done with this change"
            : "What would have happened without the rule"}
        </h3>
        <FilterSelect
          label="Time range"
          value={range}
          onChange={setRange}
          options={TIME_RANGES}
        />
      </div>
      <QueryView query={query} loading={<Skeleton className="h-24 w-full" />}>
        {(result) => (
          <div className="space-y-5">
            <TestResult
              result={result}
              isPayment={event_type === "payment"}
              turnedOff={!enabled}
            />
          </div>
        )}
      </QueryView>
    </section>
  );
}

const HOW_IT_ENDED: Partial<Record<RuleChangeStatus, string>> = {
  withdrawn: "Withdrawn",
  outdated: "Ended, because the rule was changed in the meantime",
  left: "Ended, because the person who asked is no longer an admin",
  expired: "Ended, because nobody decided within 7 days",
};

/** Those are no versions, so the history doesn't have them. */
export function ChangesNotMade({
  changes,
  fields,
}: {
  changes: RuleChange[];
  fields: RuleField[];
}) {
  const notMade = changes.filter(
    (change) => !isOpen(change) && change.status !== "approved",
  );
  if (notMade.length === 0) return null;
  return (
    <Card className="max-w-3xl">
      <CardHeader>
        <CardTitle>
          <h2>Changes that weren&apos;t made</h2>
        </CardTitle>
        <CardDescription>
          What admins asked for, but nobody approved.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="divide-y">
          {notMade.map((change) => (
            <li key={change.id} className="space-y-1 py-3 text-sm first:pt-0">
              <Lines change={change} fields={fields} />
              <p className="italic">“{change.reason}”</p>
              <p className="text-xs text-muted-foreground">
                <span title={change.asked_by}>
                  {shortName(change.asked_by)}
                </span>
                , <DateTime value={change.created_at} />
              </p>
              <p className="font-medium">
                {change.status === "rejected" ? (
                  <>
                    Rejected by {shortName(change.decided_by ?? "")}: “
                    {change.note}”
                  </>
                ) : (
                  HOW_IT_ENDED[change.status]
                )}
              </p>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

/** Nobody can prove it, so it only says what to look out for. */
export const MaybeOnePerson = () => (
  <Warning>
    One person may have used both accounts. In the 30 days before, one of them
    gave the other access, or the same admin gave it to both.
  </Warning>
);

const Warning = ({ children }: { children: React.ReactNode }) => (
  <p className="flex gap-1.5 text-xs font-medium">
    <TriangleAlert aria-hidden="true" className="size-4 shrink-0" />
    <span>{children}</span>
  </p>
);

function Lines({
  change,
  fields,
}: {
  change: RuleChange;
  fields: RuleField[];
}) {
  return (
    <ul>
      {describeRuleChange(change.before, change.after, fields).map(
        (line, place) => (
          <li key={place}>{line}</li>
        ),
      )}
    </ul>
  );
}

function Detail({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="wrap-anywhere max-sm:mb-2">{children}</dd>
    </>
  );
}
