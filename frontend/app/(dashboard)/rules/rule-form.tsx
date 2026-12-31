"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useMemo } from "react";
import { useFieldArray, useForm, useWatch } from "react-hook-form";
import { z } from "zod";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { api } from "@/lib/api";
import { describeLogicChanges, type Logic } from "@/lib/describe-rule";
import {
  EVENT_TYPES,
  OPERATORS,
  OUTCOMES,
  RULE_CATEGORIES,
} from "@/lib/labels";
import type {
  Operator,
  Rule,
  RuleField,
  RuleFields,
  RuleLogic,
  RuleVersion,
  Unit,
} from "@/lib/types";

import { REASON_MISSING, ReasonFields } from "./reason-fields";
import { RuleHistory } from "./rule-history";
import { RuleTest } from "./rule-test";
import { parseValue, UNIT_HELP, valueToInput } from "./rule-values";

const MAX_CONDITIONS = 10;
// "Allow" is what happens when no rule matches, so it isn't offered here.
const RULE_OUTCOMES = {
  challenge: OUTCOMES.challenge,
  hold: OUTCOMES.hold,
  block: OUTCOMES.block,
};

function createSchema(unitOf: (field: string) => Unit) {
  return z.object({
    name: z.string().trim().min(1, "Enter a name.").max(100),
    category: z.string(),
    event_type: z.string(),
    outcome: z.string(),
    match: z.enum(["all", "any"]),
    enabled: z.boolean(),
    reason: z.string(),
    apply_now: z.boolean(),
    conditions: z.array(
      z
        .object({ field: z.string(), op: z.string(), value: z.string() })
        .superRefine((condition, context) => {
          const unit = unitOf(condition.field);
          if (parseValue(condition.value, unit) === null) {
            context.addIssue({
              code: "custom",
              path: ["value"],
              message: UNIT_HELP[unit].error,
            });
          }
        }),
    ),
  });
}

type RuleValues = z.infer<ReturnType<typeof createSchema>>;

function initialValues(
  rule: Omit<Rule, "id" | "updated_at"> | undefined,
  fields: RuleField[],
  unitOf: (field: string) => Unit,
): RuleValues {
  const options = { reason: "", apply_now: false };
  if (!rule) {
    return {
      ...options,
      name: "",
      category: "transaction_fraud",
      event_type: "payment",
      outcome: "challenge",
      match: "all",
      enabled: true,
      conditions: [{ field: fields[0].name, op: "gte", value: "" }],
    };
  }
  return {
    ...options,
    name: rule.name,
    category: rule.category,
    event_type: rule.event_type,
    outcome: rule.outcome,
    match: rule.condition.any ? "any" : "all",
    enabled: rule.enabled,
    conditions: (rule.condition.all ?? rule.condition.any ?? []).map(
      ({ field, op, value }) => ({
        field,
        op,
        value: valueToInput(value, unitOf(field)),
      }),
    ),
  };
}

export function RuleForm({
  rule,
  options,
  canEdit,
  changeWaits = false,
}: {
  /** The rule to edit, or nothing for a new one. */
  rule?: Rule;
  options: RuleFields;
  canEdit: boolean;
  /** Another admin still has to decide on a change to this rule. */
  changeWaits?: boolean;
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const unitOf = useMemo(() => {
    const units = new Map(options.fields.map(({ name, unit }) => [name, unit]));
    return (field: string): Unit => units.get(field) ?? "count";
  }, [options.fields]);
  const schema = useMemo(() => createSchema(unitOf), [unitOf]);

  const {
    register,
    control,
    handleSubmit,
    getValues,
    setValue,
    setError,
    setFocus,
    clearErrors,
    trigger,
    formState: { errors, isSubmitting },
  } = useForm<RuleValues>({
    resolver: zodResolver(schema),
    defaultValues: initialValues(rule, options.fields, unitOf),
  });
  const conditions = useFieldArray({ control, name: "conditions" });
  const eventType = useWatch({ control, name: "event_type" });
  const watched = useWatch({ control, name: "conditions" });
  const [outcome, match, enabled, applyNow] = useWatch({
    control,
    name: ["outcome", "match", "enabled", "apply_now"],
  });

  const inForm = {
    event_type: eventType,
    outcome,
    match,
    conditions: watched,
  };

  const fieldsFor = (type: string) =>
    options.fields.filter((field) =>
      (field.event_types as string[]).includes(type),
    );
  const available = fieldsFor(eventType);

  /** A value typed for one unit means something else in another, so it's cleared. */
  function changeField(index: number, from: string, to: string) {
    const [before, after] = [unitOf(from), unitOf(to)];
    if (before === after) return;
    if (after === "yes_no") setValue(`conditions.${index}.op`, "eq");
    else if (before === "yes_no") setValue(`conditions.${index}.op`, "gte");
    setValue(`conditions.${index}.value`, after === "yes_no" ? "1" : "");
  }

  /** Replace conditions the new event type doesn't have, such as an amount on a login. */
  function dropUnavailableFields(type: string) {
    const allowed = fieldsFor(type);
    getValues("conditions").forEach((condition, index) => {
      if (!allowed.some(({ name }) => name === condition.field)) {
        setValue(`conditions.${index}`, {
          field: allowed[0].name,
          op: unitOf(condition.field) === "yes_no" ? "gte" : condition.op,
          value: "",
        });
      }
    });
  }

  function toLogic(
    values: Pick<
      RuleValues,
      "event_type" | "outcome" | "match" | "conditions"
    >,
  ): RuleLogic {
    return {
      event_type: values.event_type,
      outcome: values.outcome,
      condition: {
        [values.match]: values.conditions.map(({ field, op, value }) => ({
          field,
          op,
          value: parseValue(value, unitOf(field)),
        })),
      },
    };
  }

  // A rule that's off affects nothing, and neither does another name or category.
  const affectsPayments = rule
    ? rule.enabled &&
      describeLogicChanges(rule, toLogic(inForm) as Logic, options.fields)
        .length > 0
    : enabled;
  const needsApproval = options.approvals && affectsPayments;
  const asks = needsApproval && !applyNow;

  /** Everything that decides. The rule keeps its name, its category and whether it's on. */
  function putInForm(version: RuleVersion) {
    const old = initialValues(version, options.fields, unitOf);
    const change = { shouldDirty: true };
    setValue("event_type", old.event_type, change);
    setValue("outcome", old.outcome, change);
    setValue("match", old.match, change);
    conditions.replace(old.conditions);
    clearErrors("conditions");
  }

  async function onSubmit(values: RuleValues) {
    const reason = values.reason.trim();
    if (needsApproval && !reason) {
      setError("reason", { message: REASON_MISSING });
      // The fields are disabled until this function has ended.
      setTimeout(() => setFocus("reason"));
      return;
    }
    const body = {
      name: values.name,
      category: values.category,
      ...toLogic(values),
      reason: reason || null,
      apply_now: needsApproval && values.apply_now,
    };
    try {
      if (rule) {
        await api(`/rules/${rule.id}`, {
          method: "PUT",
          body: { ...body, version: rule.version },
        });
      } else {
        await api("/rules", {
          method: "POST",
          body: { ...body, enabled: values.enabled },
        });
      }
    } catch (error) {
      setError("root", {
        message: error instanceof Error ? error.message : "Please try again.",
      });
      return;
    }
    await queryClient.invalidateQueries({ queryKey: ["/rules"] });
    router.push("/rules");
  }

  return (
    <div className="space-y-4">
    <Card className="max-w-3xl">
      <CardContent>
        <form onSubmit={handleSubmit(onSubmit)} noValidate>
          <fieldset disabled={!canEdit || isSubmitting} className="space-y-5">
            {errors.root && (
              <Alert variant="destructive">
                <AlertDescription>{errors.root.message}</AlertDescription>
              </Alert>
            )}

            <Field data-invalid={!!errors.name}>
              <FieldLabel htmlFor="name">Name</FieldLabel>
              <Input
                id="name"
                maxLength={100}
                aria-invalid={!!errors.name}
                {...register("name")}
              />
              <FieldError errors={[errors.name]} />
            </Field>

            <div className="grid gap-5 sm:grid-cols-3">
              <Field>
                <FieldLabel htmlFor="category">Category</FieldLabel>
                <NativeSelect id="category" {...register("category")}>
                  <Options items={RULE_CATEGORIES} />
                </NativeSelect>
              </Field>
              <Field>
                <FieldLabel htmlFor="event_type">Checks</FieldLabel>
                <NativeSelect
                  id="event_type"
                  {...register("event_type", {
                    onChange: (event) =>
                      dropUnavailableFields(event.target.value),
                  })}
                >
                  <Options items={EVENT_TYPES} />
                </NativeSelect>
              </Field>
              <Field>
                <FieldLabel htmlFor="outcome">Decision</FieldLabel>
                <NativeSelect id="outcome" {...register("outcome")}>
                  <Options items={RULE_OUTCOMES} />
                </NativeSelect>
              </Field>
            </div>

            <fieldset className="space-y-3 rounded-lg border p-4">
              <legend className="px-1 text-sm font-medium">Conditions</legend>
              <Field>
                <FieldLabel htmlFor="match">This rule matches when</FieldLabel>
                <NativeSelect id="match" {...register("match")}>
                  <NativeSelectOption value="all">
                    all of these are true
                  </NativeSelectOption>
                  <NativeSelectOption value="any">
                    any of these is true
                  </NativeSelectOption>
                </NativeSelect>
              </Field>

              {conditions.fields.map((item, index) => {
                const field = watched[index]?.field ?? item.field;
                const unit = unitOf(field);
                const error = errors.conditions?.[index]?.value;
                return (
                  <div
                    key={item.id}
                    role="group"
                    aria-label={`Condition ${index + 1}`}
                    className="space-y-1"
                  >
                    <div className="flex flex-wrap items-center gap-2 sm:flex-nowrap">
                      <NativeSelect
                        aria-label="Fact"
                        className="min-w-0"
                        {...register(`conditions.${index}.field`, {
                          onChange: (event) =>
                            changeField(index, field, event.target.value),
                        })}
                      >
                        {available.map(({ name, label }) => (
                          <NativeSelectOption key={name} value={name}>
                            {label}
                          </NativeSelectOption>
                        ))}
                      </NativeSelect>
                      {unit === "yes_no" ? (
                        <NativeSelect
                          aria-label="Value"
                          className="shrink-0"
                          {...register(`conditions.${index}.value`)}
                        >
                          <NativeSelectOption value="1">Yes</NativeSelectOption>
                          <NativeSelectOption value="0">No</NativeSelectOption>
                        </NativeSelect>
                      ) : (
                        <>
                          <NativeSelect
                            aria-label="Comparison"
                            className="shrink-0"
                            {...register(`conditions.${index}.op`)}
                          >
                            {options.operators.map((operator: Operator) => (
                              <NativeSelectOption
                                key={operator}
                                value={operator}
                              >
                                {OPERATORS[operator]}
                              </NativeSelectOption>
                            ))}
                          </NativeSelect>
                          <Input
                            aria-label="Value"
                            inputMode="decimal"
                            aria-invalid={!!error}
                            className="w-28 shrink-0"
                            {...register(`conditions.${index}.value`)}
                          />
                        </>
                      )}
                      <span className="text-sm text-muted-foreground">
                        {UNIT_HELP[unit].suffix}
                      </span>
                      {canEdit && conditions.fields.length > 1 && (
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          aria-label={`Remove condition ${index + 1}`}
                          onClick={() => conditions.remove(index)}
                        >
                          <Trash2 aria-hidden="true" />
                        </Button>
                      )}
                    </div>
                    <FieldError errors={[error]} />
                  </div>
                );
              })}

              {canEdit && conditions.fields.length < MAX_CONDITIONS && (
                <Button
                  type="button"
                  variant="outline"
                  onClick={() =>
                    conditions.append({
                      field: available[0].name,
                      op: "gte",
                      value: "",
                    })
                  }
                >
                  <Plus aria-hidden="true" />
                  Add condition
                </Button>
              )}
            </fieldset>

            {!rule && (
              <Field>
                <label className="flex items-center gap-2 text-sm font-medium">
                  <input
                    type="checkbox"
                    className="size-4 accent-[var(--ring)]"
                    {...register("enabled")}
                  />
                  Turn this rule on when it&apos;s saved
                </label>
                <FieldDescription>
                  {options.approvals
                    ? "Another admin has to approve that. Until then, the rule is saved but off. You can test it below first."
                    : "Rules that are on affect the very next event. You can test this one below first."}
                </FieldDescription>
              </Field>
            )}

            {canEdit && (
              <ReasonFields
                reason={register("reason")}
                applyNow={register("apply_now")}
                needsApproval={needsApproval}
                applied={applyNow}
                otherAdmins={options.other_admins}
                changeWaits={changeWaits}
                error={errors.reason?.message}
              />
            )}

            {canEdit && (
              <div className="flex gap-3">
                <Button type="submit" size="lg">
                  {isSubmitting
                    ? "Saving…"
                    : asks
                      ? "Ask for approval"
                      : "Save rule"}
                </Button>
                <Button
                  type="button"
                  size="lg"
                  variant="ghost"
                  onClick={() => router.push("/rules")}
                >
                  Cancel
                </Button>
              </div>
            )}
          </fieldset>
        </form>
      </CardContent>
    </Card>
      <RuleTest
        ruleId={rule?.id}
        form={inForm}
        fields={options.fields}
        // A name isn't needed to test, so only the conditions are checked.
        getLogic={async () =>
          (await trigger("conditions")) ? toLogic(getValues()) : null
        }
        onUseLimit={
          canEdit
            ? (index, value) =>
                setValue(`conditions.${index}.value`, value, {
                  shouldDirty: true,
                  shouldValidate: true,
                })
            : undefined
        }
      />
      {rule && (
        <RuleHistory
          ruleId={rule.id}
          fields={options.fields}
          inForm={toLogic(inForm) as Logic}
          onUse={canEdit ? putInForm : undefined}
        />
      )}
    </div>
  );
}

function Options({ items }: { items: Record<string, string> }) {
  return Object.entries(items).map(([value, label]) => (
    <NativeSelectOption key={value} value={value}>
      {label}
    </NativeSelectOption>
  ));
}
