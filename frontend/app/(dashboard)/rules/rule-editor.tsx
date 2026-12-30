"use client";

import { PageHeader } from "@/components/page-header";
import { QueryView } from "@/components/query-view";
import type { Rule, RuleFields } from "@/lib/types";
import { useApi } from "@/lib/use-api";

import { RuleForm } from "./rule-form";

const BACK = { href: "/rules", label: "Rules" };

export function NewRuleView() {
  const options = useApi<RuleFields>("/rule-fields");
  return (
    <>
      <PageHeader back={BACK} title="New rule" />
      <QueryView query={options}>
        {(options) => <RuleForm options={options} canEdit />}
      </QueryView>
    </>
  );
}

export function EditRuleView({
  id,
  canEdit,
}: {
  id: string;
  canEdit: boolean;
}) {
  const options = useApi<RuleFields>("/rule-fields");
  const rule = useApi<Rule>(`/rules/${encodeURIComponent(id)}`, {
    fresh: true,
  });
  return (
    <>
      <PageHeader
        back={BACK}
        title={rule.data?.name ?? "Rule"}
        description={
          rule.data &&
          `Version ${rule.data.version}${canEdit ? "" : ". Only admins can change rules."}`
        }
      />
      <QueryView query={options}>
        {(options) => (
          <QueryView query={rule} notFound="This rule doesn't exist.">
            {(rule) => (
              <RuleForm options={options} rule={rule} canEdit={canEdit} />
            )}
          </QueryView>
        )}
      </QueryView>
    </>
  );
}
