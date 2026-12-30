import { randomUUID } from "node:crypto";

import { expect, test } from "@playwright/test";

import {
  newCustomer,
  reportPayment,
  rowFor,
  sendPayment,
  signInAs,
} from "./helpers";
import { E2E_API_KEY, E2E_API_URL } from "./users";

test("staff answer a client's fraud report with their own verdict", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  const { decision_id } = await sendPayment(request, customer, 900);
  await signInAs(page, "admin");
  await page.goto(`/transactions/${decision_id}`);
  await expect(page.getByText("Nobody has said yet.")).toBeVisible();

  // A reason is required, and cancelling saves nothing.
  await page.getByRole("button", { name: "Mark as fraud" }).click();
  await expect(page.getByRole("button", { name: "Save as fraud" })).toBeDisabled();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByText("Nobody has said yet.")).toBeVisible();

  // The report arrives while a note is being written. It shows up, and the note stays.
  await page.getByRole("button", { name: "Mark as genuine" }).click();
  await page.getByLabel("Why?").fill("Their son made this payment.");
  await reportPayment(request, decision_id, "fraud");
  await expect(page.getByText("Reported by the client")).toBeAttached({
    timeout: 10_000,
  });
  await expect(page.getByLabel("Why?")).toHaveValue(
    "Their son made this payment.",
  );
  await page.getByRole("button", { name: "Save as genuine" }).click();

  const history = page.getByRole("listitem").filter({ hasText: /Fraud|Genuine/ });
  await expect(history).toHaveCount(2);
  await expect(history.nth(0)).toContainText("Genuine");
  await expect(history.nth(0)).toContainText("Their son made this payment.");
  await expect(history.nth(0)).toContainText("e2e-admin@riskshield.example");
  await expect(history.nth(1)).toContainText("Fraud");
  await expect(
    page.getByRole("heading", { name: "Payment of ₹900" }),
  ).toContainText("Genuine");

  // Changing your mind is fine.
  await page.getByRole("button", { name: "Mark as fraud" }).click();
  await page.getByLabel("Why?").fill("The son says it wasn't him.");
  await page.getByRole("button", { name: "Save as fraud" }).click();
  await expect(history).toHaveCount(3);

  await page.getByRole("link", { name: "Audit log" }).click();
  await page.getByLabel("Show").selectOption("Payment verdicts");
  await expect(
    page.getByRole("link", { name: `Marked as genuine: ₹900 from ${customer}` }),
  ).toBeVisible();
  await page
    .getByRole("link", { name: `Marked as fraud: ₹900 from ${customer}` })
    .click();
  await expect(page).toHaveURL(`/transactions/${decision_id}`);
});

test("fraud that was allowed can be found", async ({ page, request }) => {
  const customer = newCustomer();
  // Separate customers, so each payment is judged alone.
  const [missed, stopped, fine] = [`${customer}_a`, `${customer}_b`, `${customer}_c`];
  const allowed = await sendPayment(request, missed, 700);
  const held = await sendPayment(request, stopped, 25_000);
  const genuine = await sendPayment(request, fine, 800);
  await sendPayment(request, `${customer}_d`, 100);
  await reportPayment(request, allowed.decision_id, "fraud");
  await reportPayment(request, held.decision_id, "fraud");
  await reportPayment(request, genuine.decision_id, "genuine");

  await signInAs(page, "analyst");
  await page.goto(`/transactions?customer=${customer}`);
  await expect(page.getByText("1–4 of 4")).toBeVisible();
  await expect(rowFor(page, missed)).toContainText("Fraud");
  await expect(rowFor(page, fine)).toContainText("Genuine");
  await expect(rowFor(page, `${customer}_d`)).toContainText("–");

  await page.getByLabel("Verdict").selectOption("Fraud");
  await expect(page.getByText("1–2 of 2")).toBeVisible();
  await page.getByLabel("Decision").selectOption("Allow");
  await expect(page.getByText("1–1 of 1")).toBeVisible();
  await expect(page).toHaveURL(/verdict=fraud&outcome=allow/);
  await expect(rowFor(page, missed)).toBeVisible();
  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(page.getByLabel("Verdict")).toHaveValue("");
});

test("a payment with an open case is decided there", async ({
  page,
  request,
}) => {
  const { decision_id } = await sendPayment(request, newCustomer(), 25_000);
  // Reviewers see what the client says, and still have to decide.
  await reportPayment(request, decision_id, "genuine");
  await signInAs(page, "analyst");
  await page.goto(`/transactions/${decision_id}`);
  await expect(page.getByText("Reported by the client")).toBeVisible();
  await expect(page.getByRole("button", { name: /^Mark as/ })).toHaveCount(0);

  await page.getByRole("link", { name: "Go to case" }).click();
  await expect(page.getByText("Reported by the client")).toBeVisible();
  await page.getByRole("button", { name: "Reject", exact: true }).click();
  await page.getByRole("button", { name: "Reject payment" }).click();
  await expect(
    page.getByText("e2e-analyst@riskshield.example rejected its case"),
  ).toBeVisible();

  await page.goto(`/transactions/${decision_id}`);
  await expect(
    page.getByRole("heading", { name: "Payment of ₹25,000" }),
  ).toContainText("Fraud");
  await expect(page.getByRole("button", { name: /^Mark as/ })).toHaveCount(2);
});

test("only payments can be marked", async ({ page, request }) => {
  const customer = newCustomer();
  const response = await request.post(`${E2E_API_URL}/v1/decisions`, {
    headers: { "X-API-Key": E2E_API_KEY, "Idempotency-Key": randomUUID() },
    data: {
      type: "signup",
      customer_id: customer,
      device_id: `dev_${customer}`,
      occurred_at: new Date().toISOString(),
    },
  });
  await signInAs(page, "analyst");
  await page.goto(`/transactions/${(await response.json()).decision_id}`);
  await expect(page.getByRole("heading", { name: "Signup" })).toBeVisible();
  await expect(page.getByText("What the rules saw")).toBeVisible();
  await expect(page.getByRole("button", { name: /^Mark as/ })).toHaveCount(0);
  await expect(page.getByText("Was it fraud?")).toHaveCount(0);
});
