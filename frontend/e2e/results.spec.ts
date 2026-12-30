import { expect, type Page, test } from "@playwright/test";

import type { Results } from "../lib/types";
import {
  newCustomer,
  reportPayment,
  rowFor,
  sendPayment,
  signInAs,
} from "./helpers";

const tile = (page: Page, label: string) =>
  page.getByText(label, { exact: true }).locator("../../..");

const total = (payments: number, rupees: number) => ({
  payments,
  amount_paise: rupees * 100,
});

const RESULTS: Results = {
  payments: 5_000,
  fraud_stopped: total(5, 60_000),
  fraud_allowed: total(10, 5_000),
  fraud_stopped_by_check: total(3, 30_000),
  fraud_passed_check: total(1, 1_00_000),
  fraud_check_unknown: total(2, 20_000),
  fraud_approved: total(4, 35_000),
  genuine: total(4_970, 20_00_000),
  genuine_stopped: total(3, 75_000),
  waiting: total(1, 25_000),
  waiting_after_check: total(2, 1_10_000),
  stopped_by_customer: total(4, 61_000),
  stopped_by_customer_fraud: total(3, 45_000),
  half_decided_in_ms: 2.51,
  almost_all_decided_in_ms: 8.04,
  rules: [
    {
      rule_id: "00000000-0000-7000-8000-000000000001",
      name: "Useful rule",
      outcome: "hold",
      enabled: true,
      fraud: 9,
      genuine: 3,
      waiting: 1,
    },
    {
      rule_id: "00000000-0000-7000-8000-000000000002",
      name: "Quiet rule",
      outcome: "block",
      enabled: false,
      fraud: 0,
      genuine: 0,
      waiting: 0,
    },
  ],
};

/** The real page with made-up figures, so every number can be checked. */
async function open(page: Page, changes: Partial<Results> = {}) {
  await signInAs(page, "analyst");
  await page.route(/\/api\/results/, (route) =>
    route.fulfill({ json: { ...RESULTS, ...changes } }),
  );
  await page.getByRole("link", { name: "Results" }).click();
  await expect(page.getByRole("heading", { name: "Results" })).toBeVisible();
}

test("fraud that got through leads to the payments themselves", async ({
  page,
  request,
}) => {
  const [missed, stopped] = [newCustomer(), newCustomer()];
  const allowed = await sendPayment(request, missed, 640);
  const held = await sendPayment(request, stopped, 25_000);
  await reportPayment(request, allowed.decision_id, "fraud");
  await reportPayment(request, held.decision_id, "fraud");

  await signInAs(page, "analyst");
  await page.getByRole("link", { name: "Results" }).click();
  await page.getByLabel("Payments from").selectOption("Last 24 hours");
  await expect(page).toHaveURL("/results?range=24h");
  await expect(tile(page, "Fraud stopped")).toContainText(/\d%/);
  await expect(tile(page, "Decision time")).toContainText(/\d ms/);
  await expect(rowFor(page, "New device, large amount")).toContainText("Hold");

  await page.getByRole("link", { name: "Allowed" }).click();
  await expect(page).toHaveURL(
    "/transactions?verdict=fraud&outcome=allow&range=24h",
  );
  await expect(page.getByLabel("Verdict")).toHaveValue("fraud");
  await expect(rowFor(page, missed)).toContainText("₹640");
  await expect(rowFor(page, stopped)).toHaveCount(0);
});

test("the figures are worked out as the page says", async ({ page }) => {
  await open(page);
  await expect(tile(page, "Fraud stopped")).toContainText(
    "32%8 of 25 payments, and 36% of the money",
  );
  await expect(tile(page, "Fraud that got through")).toContainText(
    "₹1,60,000In 17 payments",
  );
  // 0.06% isn't zero, so it doesn't say 0%.
  await expect(tile(page, "Genuine payments stopped")).toContainText(
    "Under 0.1%3 of 4,970 genuine payments",
  );
  await expect(tile(page, "Decision time")).toContainText("8 ms");
  await expect(tile(page, "Decision time")).toContainText("half took 2.5 ms");
  await expect(
    page.getByText("Not counted: 1 held or blocked payment worth ₹25,000"),
  ).toBeVisible();
  await expect(
    page.getByText(
      "Not counted: 2 payments worth ₹1,10,000, stopped by the extra check, that nobody has judged yet.",
    ),
  ).toBeVisible();
  await expect(
    page.getByText(
      "Not counted: 4 payments worth ₹61,000, which didn't go ahead because the customer had stopped their payments. Of these, 3 worth ₹45,000 were marked as fraud.",
    ),
  ).toBeVisible();

  await expect(rowFor(page, "Approved by staff")).toContainText("4₹35,00014%");
  await expect(rowFor(page, "Failed or didn't answer")).toContainText(
    "3₹30,00012%",
  );
  await expect(rowFor(page, "Passed the extra check")).toContainText(
    "1₹1,00,00040%",
  );
  await expect(rowFor(page, "Extra check without a result")).toContainText(
    "2₹20,0008%",
  );
  await expect(rowFor(page, "All fraud")).toContainText("25₹2,50,000100%");
  await expect(rowFor(page, "Useful rule")).toContainText("1393175%");
  await expect(rowFor(page, "Quiet rule")).toContainText("(off)Block0000–");
});

test("without fraud reports there is nothing to claim", async ({ page }) => {
  const none = total(0, 0);
  await open(page, {
    fraud_stopped: none,
    fraud_allowed: none,
    fraud_stopped_by_check: none,
    fraud_passed_check: none,
    fraud_check_unknown: none,
    fraud_approved: none,
    waiting: none,
    waiting_after_check: none,
    stopped_by_customer: none,
    stopped_by_customer_fraud: none,
  });
  // Not "0%" and not "100%".
  await expect(tile(page, "Fraud stopped")).toContainText(
    "–No payment was marked as fraud",
  );
  await expect(
    page.getByText("No payment from this period was marked as fraud."),
  ).toBeVisible();
  await expect(page.getByText("Not counted:")).toHaveCount(0);
});

test("a period without payments says so", async ({ page }) => {
  await open(page, { payments: 0 });
  await expect(page.getByText("No payments in this period")).toBeVisible();
  await expect(page.getByText("Fraud stopped")).toHaveCount(0);
});
