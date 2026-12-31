"use client";

import { type UseQueryResult, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { DateTime } from "@/components/date-time";
import { Link } from "@/components/link";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { api, type ApiError } from "@/lib/api";
import { accountPath, devicePath, formatNumber } from "@/lib/format";
import type {
  AiSummary as Summary,
  AiSummaryState,
  SummaryProblem,
} from "@/lib/types";
import { useApi } from "@/lib/use-api";

const WARNING =
  "Written by AI from the facts about the customer's open payments. It can be wrong.";

const PROBLEMS: Record<SummaryProblem, string> = {
  nothing_open: "The payments were decided before it was written.",
  private_data:
    "An ID was in the facts, so nothing was sent to Claude. That happens when an ID is only a short number, or when someone typed one into the name of a rule.",
  limit_reached:
    "Staff have asked for as many as they can in 24 hours. Try again later.",
  key_refused:
    "Anthropic didn't accept RiskShield's key. Tell whoever runs RiskShield.",
  request_refused:
    "Anthropic refused the request. Tell whoever runs RiskShield, because the reason is in the log.",
  unreachable: "Claude couldn't be reached. Try again in a moment.",
  declined: "Claude declined to write it.",
  check_failed:
    "What Claude wrote had a mistake, such as a number that isn't in the facts, so it was thrown away.",
  too_late: "It took too long.",
};

const pathOf = (caseId: string) =>
  `/cases/${encodeURIComponent(caseId)}/summary`;

/** Loaded beside the case, so that both are there at the same time. */
export function useAiSummary(caseId: string) {
  const query = useApi<AiSummaryState>(pathOf(caseId), {
    live: true,
    soon: (state) => state.waiting,
  });
  return { caseId, query };
}

/** What Claude wrote about the customer's open payments, and the button to ask for it. */
export function AiSummary({
  query: { caseId, query },
  openCases,
}: {
  query: { caseId: string; query: UseQueryResult<AiSummaryState, ApiError> };
  /** Of this customer. */
  openCases: number;
}) {
  const queryClient = useQueryClient();
  const heading = useRef<HTMLHeadingElement>(null);
  const asked = useRef(false);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<string>();

  const state = query.data;
  const summary = state?.summary;
  const upToDate = Boolean(summary && !summary.out_of_date);
  const waiting = asking || Boolean(state?.waiting);
  const button = waiting || Boolean(state?.can_ask);

  useEffect(() => {
    // The button they used is gone, so the keyboard would start again at the top of the page.
    if (asked.current && !button && document.activeElement === document.body)
      heading.current?.focus({ preventScroll: true });
    if (!button) asked.current = false;
  }, [button]);

  if (!state) {
    // The rest of the page works without it, and this tries again by itself.
    return (
      query.isError && (
        <p role="alert" className="text-sm text-muted-foreground">
          Couldn&apos;t load the AI summary. {query.error.message}
        </p>
      )
    );
  }

  async function ask() {
    if (waiting) return;
    asked.current = true;
    setAsking(true);
    setError(undefined);
    try {
      await api(pathOf(caseId), { method: "POST" });
    } catch (problem) {
      setError(
        problem instanceof Error ? problem.message : "Please try again.",
      );
    } finally {
      // Also after a failure: they may have just been switched off.
      await queryClient.invalidateQueries();
      setAsking(false);
    }
  }

  const failed = !waiting && !upToDate;
  // Most of them say to try again, which only helps while they can.
  const problem =
    failed &&
    !error &&
    (state.can_ask || state.problem === "nothing_open") &&
    state.problem;
  if (!button && !summary && !problem && !error) return null;

  const message = waiting
    ? "Claude is writing a summary. This usually takes a few seconds."
    : problem
      ? `There is no ${summary ? "new " : ""}summary. ${PROBLEMS[problem]}`
      : upToDate
        ? WARNING
        : summary
          ? openCases === 0
            ? "None of these payments is open any more."
            : "Other payments are open now than when this was written."
          : state.can_ask &&
            `Claude can describe this customer's open payment${openCases === 1 ? "" : "s"} and what is unusual. It gets the amounts, rules and other facts, but no IDs, names or notes.`;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2">
          <h2 ref={heading} tabIndex={-1}>
            AI summary
          </h2>
          {summary?.out_of_date && openCases > 0 && (
            <Badge variant="outline">Out of date</Badge>
          )}
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0 flex-1 basis-64 space-y-1 text-muted-foreground">
            <p
              role="status"
              className={summary && !upToDate ? "text-foreground" : ""}
            >
              {message}
            </p>
            {summary && !upToDate && <p>{WARNING}</p>}
            {failed && error && (
              <p role="alert" className="text-destructive">
                {error}
              </p>
            )}
          </div>
          {button && (
            <Button
              variant="outline"
              // Not disabled, because then the keyboard would lose its place on the page.
              aria-disabled={waiting}
              className="aria-disabled:opacity-50"
              onClick={ask}
            >
              {waiting
                ? "Writing…"
                : problem || error
                  ? "Try again"
                  : summary
                    ? "Write a new one"
                    : "Summarise"}
            </Button>
          )}
        </div>
        {summary && <Text {...summary} />}
      </CardContent>
    </Card>
  );
}

function Text(summary: Summary) {
  const names = Object.entries(summary.names);
  return (
    <>
      <dl className="max-w-3xl space-y-3 wrap-anywhere">
        {[
          ["What happened", summary.what_happened],
          ["Unusual for this customer", summary.unusual],
          ["Check before deciding", summary.check_first],
        ].map(([label, text]) => (
          <div key={label}>
            <dt className="font-medium">{label}</dt>
            <dd>{text}</dd>
          </div>
        ))}
      </dl>
      <div className="space-y-1 wrap-anywhere text-muted-foreground">
        <ul className="flex flex-wrap gap-x-4 gap-y-1">
          {names.map(([name, id]) => (
            <li key={name}>
              <span className="inline-block first-letter:uppercase">
                {name}
              </span>
              :{" "}
              <Link
                href={
                  name.startsWith("payee") ? accountPath(id) : devicePath(id)
                }
                className="text-link hover:underline"
              >
                {id}
              </Link>
            </li>
          ))}
        </ul>
        <p>
          {summary.requested_by} asked for it. Written on{" "}
          <DateTime value={summary.written_at} />
          {summary.open_payments > summary.payments &&
            `, about the ${formatNumber(summary.payments)} most urgent of ${formatNumber(summary.open_payments)} open payments`}
          .
        </p>
      </div>
    </>
  );
}
