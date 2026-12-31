"use client";

import { useQueryClient } from "@tanstack/react-query";
import { Hourglass, Plus } from "lucide-react";
import { useState } from "react";

import { OutcomeBadge } from "@/components/badges";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { Link } from "@/components/link";
import { PageHeader } from "@/components/page-header";
import { Message, QueryView } from "@/components/query-view";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { api } from "@/lib/api";
import { conditionsOf, describeCondition } from "@/lib/describe-rule";
import { EVENT_TYPES, RULE_CATEGORIES } from "@/lib/labels";
import type { Rule, RuleChange, RuleFields } from "@/lib/types";
import { useApi } from "@/lib/use-api";

import { ReasonFields } from "./reason-fields";
import { ChangesProblem } from "./rule-changes";

export function RulesView({ canEdit }: { canEdit: boolean }) {
  const rules = useApi<Rule[]>("/rules");
  const options = useApi<RuleFields>("/rule-fields");
  const changes = useApi<RuleChange[]>("/rule-changes");

  return (
    <>
      <PageHeader
        title="Rules"
        description="If several rules match, the strongest wins: block, then hold, then challenge."
      >
        {canEdit && (
          <Button asChild size="lg">
            <Link href="/rules/new">
              <Plus aria-hidden="true" />
              New rule
            </Link>
          </Button>
        )}
      </PageHeader>
      <QueryView query={options}>
        {(options) => (
          <QueryView query={rules}>
            {(rules) =>
              rules.length === 0 ? (
                <Message>
                  <p>No rules yet, so every event is allowed.</p>
                </Message>
              ) : (
                <>
                  <ChangesProblem query={changes} />
                  <RulesTable
                    rules={rules}
                    options={options}
                    changes={changes.data ?? []}
                    canEdit={canEdit}
                  />
                </>
              )
            }
          </QueryView>
        )}
      </QueryView>
    </>
  );
}

function RulesTable({
  rules,
  options,
  changes,
  canEdit,
}: {
  rules: Rule[];
  options: RuleFields;
  /** Those that another admin still has to decide on. */
  changes: RuleChange[];
  canEdit: boolean;
}) {
  const changesOf = ({ id }: Rule) =>
    changes.filter(({ rule_id }) => rule_id === id);
  return (
    <div className="overflow-hidden rounded-xl border bg-card">
      <Table>
        <TableHeader className="bg-muted">
          <TableRow>
            <TableHead>Rule</TableHead>
            <TableHead>Checks</TableHead>
            <TableHead>When</TableHead>
            <TableHead>Decision</TableHead>
            <TableHead>On</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rules.map((rule) => (
            <TableRow key={rule.id}>
              <TableCell className="align-top whitespace-normal">
                <Link
                  href={`/rules/${rule.id}`}
                  className="font-medium text-link hover:underline"
                >
                  {rule.name}
                </Link>
                <p className="text-muted-foreground">
                  {RULE_CATEGORIES[rule.category]}
                </p>
                <ApprovalBadges changes={changesOf(rule)} />
              </TableCell>
              <TableCell className="align-top">
                {EVENT_TYPES[rule.event_type]}
              </TableCell>
              <TableCell className="min-w-64 align-top whitespace-normal">
                <ConditionSummary rule={rule} fields={options.fields} />
              </TableCell>
              <TableCell className="align-top">
                <OutcomeBadge outcome={rule.outcome} />
              </TableCell>
              <TableCell className="align-top">
                {canEdit ? (
                  <RuleSwitch
                    rule={rule}
                    options={options}
                    changeWaits={changesOf(rule).some(isWaiting)}
                  />
                ) : rule.enabled ? (
                  "On"
                ) : (
                  "Off"
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

function ConditionSummary({
  rule,
  fields,
}: {
  rule: Rule;
  fields: RuleFields["fields"];
}) {
  const conditions = conditionsOf(rule.condition);
  return (
    <>
      {conditions.length > 1 && (
        <p className="text-muted-foreground">
          {rule.condition.all ? "All of these:" : "Any of these:"}
        </p>
      )}
      <ul>
        {conditions.map((condition, index) => (
          <li key={index}>{describeCondition(condition, fields)}</li>
        ))}
      </ul>
    </>
  );
}

const isWaiting = ({ status }: RuleChange) => status === "waiting";

function ApprovalBadges({ changes }: { changes: RuleChange[] }) {
  const badges = [
    changes.some(isWaiting) && "Change waits",
    changes.some(({ status }) => status === "unapproved") && "Not approved yet",
  ].filter((text) => text !== false);
  return badges.map((text) => (
    <Badge key={text} variant="outline" className="mt-1 mr-1 gap-1 bg-card">
      <Hourglass aria-hidden="true" />
      {text}
    </Badge>
  ));
}

const NOTHING_CHOSEN = { reason: "", applyNow: false };

function RuleSwitch({
  rule,
  options,
  changeWaits,
}: {
  rule: Rule;
  options: RuleFields;
  changeWaits: boolean;
}) {
  const queryClient = useQueryClient();
  const [{ reason, applyNow }, setChosen] = useState(NOTHING_CHOSEN);
  const next = !rule.enabled;
  const asks = options.approvals && !applyNow;
  return (
    <ConfirmDialog
      trigger={
        // The switch moves only once the change is saved.
        <SwitchTrigger
          checked={rule.enabled}
          aria-label={`${rule.name} is on`}
        />
      }
      title={next ? `Turn on “${rule.name}”?` : `Turn off “${rule.name}”?`}
      description={
        asks
          ? `It stays ${next ? "off" : "on"} until another admin has approved this.`
          : next
            ? "New events will be checked against this rule straight away."
            : "New events will no longer be checked against this rule. Past decisions stay as they are."
      }
      confirmLabel={asks ? "Ask for approval" : next ? "Turn on" : "Turn off"}
      ready={!options.approvals || reason.trim() !== ""}
      onCancel={() => setChosen(NOTHING_CHOSEN)}
      onConfirm={async () => {
        await api(`/rules/${rule.id}/status`, {
          method: "PATCH",
          body: {
            enabled: next,
            reason: reason.trim() || null,
            apply_now: options.approvals && applyNow,
          },
        });
        setChosen(NOTHING_CHOSEN);
        await queryClient.invalidateQueries();
      }}
    >
      <ReasonFields
        reason={{
          value: reason,
          onChange: (event) =>
            setChosen({ applyNow, reason: event.target.value }),
        }}
        applyNow={{
          checked: applyNow,
          onChange: (event) =>
            setChosen({ reason, applyNow: event.target.checked }),
        }}
        needsApproval={options.approvals}
        applied={applyNow}
        otherAdmins={options.other_admins}
        changeWaits={changeWaits}
      />
    </ConfirmDialog>
  );
}

/** The dialog marks its trigger "open" or "closed", which would hide "checked". */
function SwitchTrigger(props: React.ComponentProps<typeof Switch>) {
  return (
    <Switch {...props} data-state={props.checked ? "checked" : "unchecked"} />
  );
}
