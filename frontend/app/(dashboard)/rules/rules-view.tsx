"use client";

import { useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";

import { OutcomeBadge } from "@/components/badges";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { Link } from "@/components/link";
import { PageHeader } from "@/components/page-header";
import { Message, QueryView } from "@/components/query-view";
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
import { formatValue } from "@/lib/format";
import { EVENT_TYPES, OPERATORS, RULE_CATEGORIES } from "@/lib/labels";
import type { Rule, RuleField, RuleFields } from "@/lib/types";
import { useApi } from "@/lib/use-api";

export function RulesView({ canEdit }: { canEdit: boolean }) {
  const rules = useApi<Rule[]>("/rules");
  const fields = useApi<RuleFields>("/rule-fields");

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
      <QueryView query={fields}>
        {({ fields }) => (
          <QueryView query={rules}>
            {(rules) =>
              rules.length === 0 ? (
                <Message>
                  <p>No rules yet, so every event is allowed.</p>
                </Message>
              ) : (
                <RulesTable rules={rules} fields={fields} canEdit={canEdit} />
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
  fields,
  canEdit,
}: {
  rules: Rule[];
  fields: RuleField[];
  canEdit: boolean;
}) {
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
              </TableCell>
              <TableCell className="align-top">
                {EVENT_TYPES[rule.event_type]}
              </TableCell>
              <TableCell className="min-w-64 align-top whitespace-normal">
                <ConditionSummary rule={rule} fields={fields} />
              </TableCell>
              <TableCell className="align-top">
                <OutcomeBadge outcome={rule.outcome} />
              </TableCell>
              <TableCell className="align-top">
                {canEdit ? (
                  <RuleSwitch rule={rule} />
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
  fields: RuleField[];
}) {
  const conditions = rule.condition.all ?? rule.condition.any ?? [];
  return (
    <>
      {conditions.length > 1 && (
        <p className="text-muted-foreground">
          {rule.condition.all ? "All of these:" : "Any of these:"}
        </p>
      )}
      <ul>
        {conditions.map((condition, index) => {
          const field = fields.find(({ name }) => name === condition.field);
          return (
            <li key={index}>
              {field?.label ?? condition.field}:{" "}
              {field?.unit !== "yes_no" && `${OPERATORS[condition.op]} `}
              {formatValue(condition.value, field?.unit ?? "count")}
            </li>
          );
        })}
      </ul>
    </>
  );
}

function RuleSwitch({ rule }: { rule: Rule }) {
  const queryClient = useQueryClient();
  const next = !rule.enabled;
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
        next
          ? "New events will be checked against this rule straight away."
          : "New events will no longer be checked against this rule. Past decisions stay as they are."
      }
      confirmLabel={next ? "Turn on" : "Turn off"}
      onConfirm={async () => {
        await api(`/rules/${rule.id}/status`, {
          method: "PATCH",
          body: { enabled: next },
        });
        await queryClient.invalidateQueries();
      }}
    />
  );
}

/** The dialog marks its trigger "open" or "closed", which would hide "checked". */
function SwitchTrigger(props: React.ComponentProps<typeof Switch>) {
  return (
    <Switch {...props} data-state={props.checked ? "checked" : "unchecked"} />
  );
}
