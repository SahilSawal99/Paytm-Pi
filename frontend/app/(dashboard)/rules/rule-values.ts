import { paiseToInput, parseRupees } from "@/lib/format";
import type { Unit } from "@/lib/types";

/** What's in the form for one condition. The value is as typed. */
export type ConditionInput = { field: string; op: string; value: string };

export const UNIT_HELP: Record<Unit, { suffix: string; error: string }> = {
  paise: { suffix: "rupees", error: "Enter an amount, such as 20000." },
  hours: { suffix: "hours", error: "Enter a number of hours, such as 24." },
  count: { suffix: "", error: "Enter a whole number, such as 5." },
  percent: { suffix: "%", error: "Enter a percentage, such as 80." },
  times: { suffix: "times", error: "Enter a number, such as 2 or 2.5." },
  yes_no: { suffix: "", error: "Choose yes or no." },
};

export function parseValue(text: string, unit: Unit): number | null {
  if (unit === "paise") return parseRupees(text);
  const pattern =
    unit === "hours" || unit === "percent" || unit === "times"
      ? /^\d{1,9}(\.\d{1,4})?$/
      : /^\d{1,9}$/;
  return pattern.test(text.trim()) ? Number(text) : null;
}

export const valueToInput = (value: number, unit: Unit): string =>
  unit === "paise" ? paiseToInput(value) : String(value);
