import type { AccountSummary, Unit } from "./types";

const rupees = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  trailingZeroDisplay: "stripIfInteger",
});
const number = new Intl.NumberFormat("en-IN");
const change = new Intl.NumberFormat("en-IN", { signDisplay: "exceptZero" });
const rupeeChange = new Intl.NumberFormat("en-IN", {
  ...rupees.resolvedOptions(),
  signDisplay: "exceptZero",
});
const percent = new Intl.NumberFormat("en-IN", {
  style: "percent",
  maximumFractionDigits: 1,
});
const dateTime = new Intl.DateTimeFormat("en-IN", {
  dateStyle: "medium",
  timeStyle: "medium",
});
const time = new Intl.DateTimeFormat("en-IN", { timeStyle: "short" });

export const formatPaise = (paise: number) => rupees.format(paise / 100);
export const formatNumber = (value: number) => number.format(value);
/** "+47" or "-3". */
export const formatChange = (value: number) => change.format(value);
export const formatPaiseChange = (paise: number) =>
  rupeeChange.format(paise / 100);
export const formatPercent = (ratio: number) => percent.format(ratio);

/** "27%", or a dash without a whole. Says 0% or 100% only when it's exactly that. */
export function formatShare(part: number, whole: number): string {
  if (whole === 0) return "–";
  const ratio = part / whole;
  if (ratio > 0 && ratio < 0.001) return "Under 0.1%";
  if (ratio < 1 && ratio > 0.999) return "Over 99.9%";
  return formatPercent(ratio);
}

/** "1 payment" or "2 payments". */
export const formatCount = (count: number, noun: string) =>
  `${formatNumber(count)} ${noun}${count === 1 ? "" : "s"}`;

export const formatMilliseconds = (value: number | null) =>
  value === null ? "–" : `${formatNumber(Math.round(value * 10) / 10)} ms`;

/** In the reader's own time zone. */
export const formatDateTime = (iso: string) => dateTime.format(new Date(iso));
export const formatTime = (iso: string) => time.format(new Date(iso));

/** Rounded down, so there is never less time than it says. */
export const formatTimeLeft = (milliseconds: number) =>
  `${formatDuration(milliseconds)} left`;

export function formatDuration(milliseconds: number): string {
  const minutes = Math.floor(milliseconds / 60_000);
  if (minutes < 1) return "Less than a minute";
  if (minutes < 120) return formatCount(minutes, "minute");
  const hours = Math.floor(minutes / 60);
  return hours < 48
    ? `${hours} hours`
    : `${formatNumber(Math.floor(hours / 24))} days`;
}

export function formatValue(value: number, unit: Unit): string {
  if (unit === "paise") return formatPaise(value);
  if (unit === "hours")
    return `${formatNumber(value)} ${value === 1 ? "hour" : "hours"}`;
  if (unit === "percent") return `${formatNumber(value)}%`;
  if (unit === "times") return `${formatNumber(value)} times`;
  if (unit === "yes_no") return value ? "Yes" : "No";
  return formatNumber(value);
}

/** Colleagues' addresses all end the same way. */
export const shortName = (email: string) => email.split("@")[0];

/** An account's page, and its path in the API. */
export const accountPath = (id: string) =>
  `/accounts/${encodeURIComponent(id)}`;

/** The same for a device. */
export const devicePath = (id: string) => `/devices/${encodeURIComponent(id)}`;

/** IDs such as "name@bank" arrive encoded. An impossible one is left to say it's unknown. */
export function idFromPath(id: string): string {
  try {
    return decodeURIComponent(id);
  } catch {
    return id;
  }
}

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
