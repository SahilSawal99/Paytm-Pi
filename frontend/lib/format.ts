import type { AccountSummary, Unit } from "./types";

const rupees = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  trailingZeroDisplay: "stripIfInteger",
});
const number = new Intl.NumberFormat("en-IN");
const percent = new Intl.NumberFormat("en-IN", {
  style: "percent",
  maximumFractionDigits: 1,
});
const dateTime = new Intl.DateTimeFormat("en-IN", {
  dateStyle: "medium",
  timeStyle: "medium",
});

export const formatPaise = (paise: number) => rupees.format(paise / 100);
export const formatNumber = (value: number) => number.format(value);
export const formatPercent = (ratio: number) => percent.format(ratio);
/** In the reader's own time zone. */
export const formatDateTime = (iso: string) => dateTime.format(new Date(iso));

export function formatValue(value: number, unit: Unit): string {
  if (unit === "paise") return formatPaise(value);
  if (unit === "hours")
    return `${formatNumber(value)} ${value === 1 ? "hour" : "hours"}`;
  if (unit === "percent") return `${formatNumber(value)}%`;
  if (unit === "yes_no") return value ? "Yes" : "No";
  return formatNumber(value);
}

/** An account's page, and its path in the API. */
export const accountPath = (id: string) =>
  `/accounts/${encodeURIComponent(id)}`;

/** "80%", or a dash when nothing came in to pass on. */
export const passedOn = (account: AccountSummary) =>
  account.received_24h_paise === 0
    ? "–"
    : formatValue(account.passed_on_percent_24h, "percent");

const RUPEES = /^\d{1,13}(\.\d{1,2})?$/;

/** "20,000.50" to 2000050 without floating-point maths. Null if it isn't an amount. */
export function parseRupees(text: string): number | null {
  const clean = text.replaceAll(",", "").trim();
  if (!RUPEES.test(clean)) return null;
  const [whole, fraction = ""] = clean.split(".");
  return Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
}

export function paiseToInput(paise: number): string {
  const fraction = paise % 100;
  const whole = String(Math.floor(paise / 100));
  return fraction ? `${whole}.${String(fraction).padStart(2, "0")}` : whole;
}
