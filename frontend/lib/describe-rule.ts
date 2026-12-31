import { formatValue } from "./format";
import { EVENT_TYPES, OPERATORS, OUTCOMES, RULE_CATEGORIES } from "./labels";
import type {
  Condition,
  ConditionGroup,
  Rule,
  RuleField,
  RuleSnapshot,
} from "./types";

/** The part of a rule that decides. */
export type Logic = Pick<Rule, "event_type" | "condition" | "outcome">;
export type RuleContent = Logic & Pick<Rule, "name" | "category">;

export const conditionsOf = ({ all, any }: ConditionGroup): Condition[] =>
  all ?? any ?? [];

/** Such as "at least ₹20,000", or "Yes". */
function describeLimit({ field, op, value }: Condition, fields: RuleField[]) {
  const unit = fields.find(({ name }) => name === field)?.unit ?? "count";
  const text = formatValue(value, unit);
  return unit === "yes_no" ? text : `${OPERATORS[op]} ${text}`;
}

const labelOf = ({ field }: Condition, fields: RuleField[]) =>
  fields.find(({ name }) => name === field)?.label ?? field;

/** Such as "Payment amount: at least ₹20,000". */
export const describeCondition = (condition: Condition, fields: RuleField[]) =>
  `${labelOf(condition, fields)}: ${describeLimit(condition, fields)}`;

const matchesWhen = ({ all }: ConditionGroup) =>
  all ? "all of its conditions are true" : "any of its conditions is true";

/** What the whole rule says, one line per part. */
export function describeLogic(logic: Logic, fields: RuleField[]): string[] {
  const conditions = conditionsOf(logic.condition);
  return [
    `Checks: ${EVENT_TYPES[logic.event_type]}`,
    `Decision: ${OUTCOMES[logic.outcome]}`,
    ...(conditions.length > 1
      ? [`Matches when: ${matchesWhen(logic.condition)}`]
      : []),
    ...conditions.map((condition) => describeCondition(condition, fields)),
  ];
}

/** What's different, one line per part. Empty if both decide in the same way. */
export function describeLogicChanges(
  before: Logic,
  after: Logic,
  fields: RuleField[],
): string[] {
  const changes: string[] = [];
  const compare = (name: string, from: string, to: string) => {
    if (from !== to) changes.push(`${name}: ${from} → ${to}`);
  };
  compare(
    "Checks",
    EVENT_TYPES[before.event_type],
    EVENT_TYPES[after.event_type],
  );
  compare("Decision", OUTCOMES[before.outcome], OUTCOMES[after.outcome]);
  compare(
    "Matches when",
    matchesWhen(before.condition),
    matchesWhen(after.condition),
  );
  changes.push(
    ...conditionChanges(
      conditionsOf(before.condition),
      conditionsOf(after.condition),
      fields,
    ),
  );
  return changes;
}

/** The same for a whole rule, with its name and category. */
export function describeChanges(
  before: RuleContent,
  after: RuleContent,
  fields: RuleField[],
): string[] {
  return [
    ...(before.name === after.name
      ? []
      : [`Name: “${before.name}” → “${after.name}”`]),
    ...(before.category === after.category
      ? []
      : [
          `Category: ${RULE_CATEGORIES[before.category]} → ${RULE_CATEGORIES[after.category]}`,
        ]),
    ...describeLogicChanges(before, after, fields),
  ];
}

/** The same, and whether the rule was turned on or off. */
export const describeRuleChange = (
  before: RuleSnapshot,
  after: RuleSnapshot,
  fields: RuleField[],
): string[] => [
  ...describeChanges(before, after, fields),
  ...(before.enabled === after.enabled
    ? []
    : [after.enabled ? "Turned on" : "Turned off"]),
];

function conditionChanges(
  before: Condition[],
  after: Condition[],
  fields: RuleField[],
): string[] {
  const same = (one: Condition, other?: Condition) =>
    one.field === other?.field &&
    one.op === other.op &&
    one.value === other.value;
  /** Takes the first that fits, so that each one is only used once. */
  const take = (from: Condition[], fits: (condition: Condition) => boolean) => {
    const place = from.findIndex(fits);
    return place < 0 ? undefined : from.splice(place, 1)[0];
  };

  const added = [...after];
  const gone = before.filter((old) => !take(added, (now) => same(old, now)));
  const changes = gone.map((old) => {
    const now = take(added, ({ field }) => field === old.field);
    return now
      ? `${describeCondition(old, fields)} → ${describeLimit(now, fields)}`
      : `Condition removed: ${describeCondition(old, fields)}`;
  });
  for (const now of added) {
    changes.push(`Condition added: ${describeCondition(now, fields)}`);
  }
  if (!changes.length && before.some((old, place) => !same(old, after[place])))
    changes.push("Conditions in another order");
  return changes;
}
