import { expect, type Page, test } from "@playwright/test";

import {
  newCustomer,
  reportPayment,
  sendPayment,
  signInAs,
} from "./helpers";

/** Five payments to e2e_landlord, up to ₹4,000. Added by the server that runs these tests. */
const REGULAR = "e2e_regular";

function usual(page: Page, label: string) {
  return page
    .locator("dl > div")
    .filter({ has: page.getByText(label, { exact: true }) })
    .locator("dd");
}

test("staff compare a held payment with what is usual, then approve it", async ({
  page,
  request,
}) => {
  const payee = newCustomer();
  const held = await sendPayment(request, REGULAR, 15_000, payee);
  expect(held.outcome).toBe("hold");

  await signInAs(page, "analyst");
  await page.goto(`/transactions/${held.decision_id}`);
  await page.getByRole("link", { name: "Go to case" }).click();
  await expect(page.getByText("Unusual amount to a new payee")).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "What is usual for this customer" }),
  ).toBeVisible();
  await expect(usual(page, "Paid this payee before")).toHaveText("Never");
  await expect(usual(page, "Largest payment in 90 days")).toHaveText("₹4,000");
  await expect(usual(page, "This payment, compared with that")).toHaveText(
    "3.7 times as much",
  );
  await expect(usual(page, "Payments in 90 days")).toHaveText("5");

  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await expect(
    page.getByText("the payee no longer counts as new to this customer"),
  ).toBeVisible();
  await page.getByRole("button", { name: "Approve payment" }).click();
  await expect(page.getByText(/Approved by e2e-analyst/)).toBeVisible();
  const next = await sendPayment(request, REGULAR, 15_000, payee);
  expect(next.outcome).toBe("allow");

  await page.goto(`/transactions/${next.decision_id}`);
  await expect(usual(page, "Paid this payee before")).toHaveText(
    /^1 timeFirst on /,
  );
});

test("a made-up past payment doesn't look like a decision", async ({
  page,
}) => {
  await signInAs(page, "analyst");
  await page.goto(`/transactions?customer=${REGULAR}`);
  await page
    .getByRole("row")
    .filter({ hasText: "₹4,000" })
    .getByRole("link")
    .click();
  await expect(
    page.getByText("This payment is made-up history. No rule has checked it."),
  ).toBeVisible();
  await expect(usual(page, "Payments in 90 days")).toBeVisible();
  await expect(page.getByText("Decided in")).toHaveCount(0);
  await expect(page.getByText("What the rules saw")).toHaveCount(0);
});

test("a new customer has nothing to compare with", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  const first = await sendPayment(request, customer, 500);
  await signInAs(page, "analyst");
  await page.goto(`/transactions/${first.decision_id}`);
  await expect(usual(page, "Largest payment in 90 days")).toHaveText("None");
  await expect(usual(page, "This payment, compared with that")).toHaveText(
    "Nothing to compare with",
  );
  await expect(usual(page, "Payments in 90 days")).toHaveText("0");

  // Fraud reported while the page is open shows up by itself.
  const second = await sendPayment(request, customer, 500);
  await page.goto(`/transactions/${second.decision_id}`);
  await expect(usual(page, "Paid this payee before")).toHaveText(/^1 timeF/);
  await reportPayment(request, first.decision_id, "fraud");
  await expect(usual(page, "Paid this payee before")).toHaveText(
    /^1 time, 1 marked as fraudFirst on /,
    { timeout: 15_000 },
  );

  const own = await sendPayment(request, customer, 500, customer);
  await page.goto(`/transactions/${own.decision_id}`);
  await expect(usual(page, "Paid this payee before")).toHaveText(
    "Their own account",
  );
});
