"use client";

import { PageHeader } from "@/components/page-header";
import { QueryView } from "@/components/query-view";
import type { Rule, RuleChange, RuleFields } from "@/lib/types";
import { useApi } from "@/lib/use-api";

import { ChangesNotMade, ChangesProblem, OpenChanges } from "./rule-changes";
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
  const changes = useApi<RuleChange[]>(
    `/rules/${encodeURIComponent(id)}/changes`,
  );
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
              <div className="space-y-4">
                <ChangesProblem query={changes} />
                {changes.data && (
                  <OpenChanges
                    changes={changes.data}
                    changedAt={rule.updated_at}
                    fields={options.fields}
                    canEdit={canEdit}
                  />
                )}
                <RuleForm
                  // An approved change makes another version, which the form then has to show.
                  key={rule.version}
                  options={options}
                  rule={rule}
                  canEdit={canEdit}
                  changeWaits={changes.data?.some(
                    ({ status }) => status === "waiting",
                  )}
                />
                {changes.data && (
                  <ChangesNotMade
                    changes={changes.data}
                    fields={options.fields}
                  />
                )}
              </div>
            )}
          </QueryView>
        )}
      </QueryView>
    </>
  );
}
