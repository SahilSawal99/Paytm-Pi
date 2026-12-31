"use client";

import { useState } from "react";

import { DateTime } from "@/components/date-time";
import { QueryView } from "@/components/query-view";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  describeLogic,
  describeLogicChanges,
  describeRuleChange,
  type Logic,
} from "@/lib/describe-rule";
import { formatDuration, formatNumber, shortName } from "@/lib/format";
import type { RuleApproval, RuleField, RuleVersion } from "@/lib/types";
import { useApi } from "@/lib/use-api";

import { MaybeOnePerson } from "./rule-changes";

const SHOWN_AT_FIRST = 10;

/** Every version of a saved rule, and how it did. */
export function RuleHistory({
  ruleId,
  fields,
  inForm,
  onUse,
}: {
  ruleId: string;
  fields: RuleField[];
  /** What the form says now. */
  inForm: Logic;
  /** Puts a version in the form. Leave out for people who can't change rules. */
  onUse?: (version: RuleVersion) => void;
}) {
  const history = useApi<RuleVersion[]>(
    `/rules/${encodeURIComponent(ruleId)}/versions`,
    { fresh: true },
  );
  return (
    <Card className="max-w-3xl">
      <CardHeader>
        <CardTitle>
          <h2>History</h2>
        </CardTitle>
        <CardDescription>
          Every version of this rule, and how the payments that it matched
          turned out. Genuine payments include those that nobody has reported.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <QueryView
          query={history}
          loading={<Skeleton className="h-24 w-full" />}
        >
          {(versions) => (
            <Versions
              versions={versions}
              fields={fields}
              inForm={inForm}
              onUse={onUse}
            />
          )}
        </QueryView>
      </CardContent>
    </Card>
  );
}

function Versions({
  versions,
  fields,
  inForm,
  onUse,
}: {
  /** Newest first. */
  versions: RuleVersion[];
  fields: RuleField[];
  inForm: Logic;
  onUse?: (version: RuleVersion) => void;
}) {
  const [all, setAll] = useState(false);
  const [chosen, setChosen] = useState<number | null>(null);
  const same = (one: Logic, other: Logic) =>
    describeLogicChanges(one, other, fields).length === 0;
  const [current] = versions;
  const changed = !same(inForm, current);
  // Several versions can decide in the same way, so the chosen one is looked for first.
  const inUse = versions.filter((version) => same(inForm, version));
  const used =
    changed && (inUse.find(({ version }) => version === chosen) ?? inUse.at(0));

  // A rule can have been for payments at first, and for logins later.
  const forPayments = versions.some(({ fraud }) => fraud !== null);
  const forOthers = versions.some(({ fraud }) => fraud === null);
  const count = (value: number | null) =>
    value === null ? "–" : formatNumber(value);
  const lasted = ({ on_seconds }: RuleVersion) =>
    on_seconds === null ? "Off" : formatDuration(on_seconds * 1000);

  return (
    <div className="space-y-3">
      <div role="status">
        {used && (
          <p className="text-sm font-medium">
            Version {used.version} is in the form above, but it isn&apos;t saved
            yet.
          </p>
        )}
      </div>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Version</TableHead>
            <TableHead>What changed</TableHead>
            <TableHead className="max-sm:hidden">On for</TableHead>
            {forOthers && (
              <TableHead className="text-right max-sm:hidden">
                Matched
              </TableHead>
            )}
            {forPayments && (
              <>
                <TableHead className="text-right max-sm:hidden">
                  Fraud
                </TableHead>
                <TableHead className="text-right max-sm:hidden">
                  Genuine
                </TableHead>
                <TableHead className="text-right whitespace-normal max-sm:hidden">
                  Not judged
                </TableHead>
              </>
            )}
            {onUse && (
              <TableHead>
                <span className="sr-only">Use</span>
              </TableHead>
            )}
          </TableRow>
        </TableHeader>
        <TableBody>
          {versions
            .slice(0, all ? undefined : SHOWN_AT_FIRST)
            .map((version, place) => (
              <TableRow key={version.version} className="align-top">
                <TableCell className="align-top font-medium tabular-nums">
                  {version.version}
                  {version === current && (
                    <Badge variant="outline" className="mt-1 flex">
                      Current
                    </Badge>
                  )}
                </TableCell>
                <TableCell className="align-top whitespace-normal sm:min-w-52">
                  <WhatChanged
                    version={version}
                    before={versions[place + 1]}
                    fields={fields}
                  />
                  {/* There's no room for the columns on a phone. */}
                  <p className="sm:hidden">
                    {[
                      version.on_seconds === null
                        ? "Off"
                        : `On for: ${lasted(version)}`,
                      version.fraud === null
                        ? `Matched: ${formatNumber(version.matched)}`
                        : `Fraud: ${count(version.fraud)}. Genuine: ${count(version.genuine)}. Not judged: ${count(version.waiting)}`,
                    ].join(". ")}
                  </p>
                </TableCell>
                <TableCell className="align-top max-sm:hidden">
                  {lasted(version)}
                </TableCell>
                {forOthers && (
                  <TableCell className="text-right align-top tabular-nums max-sm:hidden">
                    {formatNumber(version.matched)}
                  </TableCell>
                )}
                {forPayments &&
                  (["fraud", "genuine", "waiting"] as const).map((name) => (
                    <TableCell
                      key={name}
                      className="text-right align-top tabular-nums max-sm:hidden"
                    >
                      {count(version[name])}
                    </TableCell>
                  ))}
                {onUse && (
                  <TableCell className="text-right align-top">
                    {/* Nothing to go back to if it decides like the rule does now. */}
                    {(changed || !same(version, current)) && (
                      <UseVersion
                        version={version.version}
                        used={inUse.includes(version)}
                        onUse={() => {
                          setChosen(version.version);
                          onUse(version);
                        }}
                      />
                    )}
                  </TableCell>
                )}
              </TableRow>
            ))}
        </TableBody>
      </Table>
      {!all && versions.length > SHOWN_AT_FIRST && (
        <Button variant="outline" onClick={() => setAll(true)}>
          Show all {formatNumber(versions.length)} versions
        </Button>
      )}
    </div>
  );
}

function WhatChanged({
  version,
  before,
  fields,
}: {
  version: RuleVersion;
  /** The one that it replaced. Undefined for the first. */
  before?: RuleVersion;
  fields: RuleField[];
}) {
  const lines = before
    ? describeRuleChange(before, version, fields)
    : [
        version.changed_by ? "Created" : "Came with RiskShield",
        ...describeLogic(version, fields),
      ];
  return (
    <>
      <ul>
        {lines.map((line, place) => (
          <li key={place}>{line}</li>
        ))}
        {version.same_as && <li>Same as version {version.same_as}</li>}
      </ul>
      {version.reason && <p className="italic">“{version.reason}”</p>}
      <p className="text-xs text-muted-foreground">
        {version.changed_by && (
          <>
            <span title={version.changed_by}>
              {shortName(version.changed_by)}
            </span>
            ,{" "}
          </>
        )}
        <DateTime value={version.created_at} />
      </p>
      {version.approval && <Approval approval={version.approval} />}
    </>
  );
}

function Approval({ approval }: { approval: RuleApproval }) {
  if (!approval.by || !approval.at) {
    return (
      <p className="text-xs font-medium">Counts without approval so far</p>
    );
  }
  return (
    <>
      <p className="text-xs text-muted-foreground">
        {approval.applied_first ? "Approved afterwards by" : "Approved by"}{" "}
        <span title={approval.by}>{shortName(approval.by)}</span>
        {approval.applied_first && (
          <>
            , <DateTime value={approval.at} />
          </>
        )}
      </p>
      {approval.maybe_one_person && <MaybeOnePerson />}
    </>
  );
}

/** Stays a button when it's used, so that keyboard users don't lose their place. */
function UseVersion({
  version,
  used,
  onUse,
}: {
  version: number;
  used: boolean;
  onUse: () => void;
}) {
  return (
    <Button
      variant="outline"
      size="sm"
      aria-disabled={used}
      aria-label={
        used ? `In the form: ${version}` : `Use this version: ${version}`
      }
      onClick={used ? undefined : onUse}
    >
      {used ? (
        "In the form"
      ) : (
        <span>
          Use<span className="max-sm:hidden"> this version</span>
        </span>
      )}
    </Button>
  );
}
