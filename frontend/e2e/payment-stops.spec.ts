import { expect, test } from "@playwright/test";

import {
  dialogSaved,
  newCustomer,
  reportPayment,
  rowFor,
  sendPayment,
  signInAs,
  stopPayments,
} from "./helpers";

test("staff stop a customer's payments and allow them again", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  await sendPayment(request, customer, 500);
  await signInAs(page, "admin");
  await page.goto(`/accounts/${customer}`);
  const title = page.getByRole("heading", { name: customer });
  const history = page
    .getByRole("listitem")
    .filter({ hasText: /Payments (stopped|allowed)/ });
  await expect(page.getByText(/payments have never been stopped/)).toBeVisible();

  // Cancel changes nothing.
  await page.getByRole("button", { name: "Stop payments" }).click();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(title).not.toContainText("Payments stopped");
  expect((await sendPayment(request, customer, 500)).outcome).toBe("allow");

  await page.getByRole("button", { name: "Stop payments" }).click();
  await page.getByRole("button", { name: "Stop all payments" }).click();
  await expect(title).toContainText("Payments stopped");
  await expect(history).toHaveCount(1);
  await expect(history).toContainText("e2e-admin@riskshield.example");
  const blocked = await sendPayment(request, customer, 500);
  expect(blocked.outcome).toBe("block");

  // The payment says why, and there is no case to review.
  await page.goto(`/transactions/${blocked.decision_id}`);
  await expect(page.getByText("Payments stopped by the customer")).toBeVisible();
  await expect(page.getByRole("button", { name: "Mark as fraud" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Go to case" })).toHaveCount(0);

  await page.getByRole("link", { name: "Accounts" }).click();
  await page.getByLabel("Show").selectOption("Payments stopped");
  await expect(rowFor(page, customer)).toContainText("Payments stopped");
  await rowFor(page, customer).getByRole("link").click();

  // Undoing it needs a note.
  await page.getByRole("button", { name: "Allow payments again" }).click();
  const confirm = page.getByRole("button", { name: "Allow payments", exact: true });
  await expect(confirm).toBeDisabled();
  await page.getByLabel("How did you check?").fill("Called their saved number.");
  await confirm.click();
  await expect(history).toHaveCount(2);
  await expect(history.first()).toContainText("Payments allowed again");
  await expect(history.first()).toContainText("Called their saved number.");
  await expect(title).not.toContainText("Payments stopped");
  expect((await sendPayment(request, customer, 500)).outcome).toBe("allow");

  await page.goto("/accounts?show=stopped");
  await expect(page.getByRole("heading", { name: "Accounts" })).toBeVisible();
  await expect(page.getByLabel("Show")).toHaveValue("stopped");
  await expect(rowFor(page, customer)).toHaveCount(0);

  await page.getByRole("link", { name: "Audit log" }).click();
  await page.getByLabel("Show").selectOption("Account actions");
  await expect(
    page.getByRole("link", { name: `Stopped payments from ${customer}` }),
  ).toBeVisible();
  await page
    .getByRole("link", { name: `Allowed payments from ${customer} again` })
    .click();
  await expect(title).toBeVisible();
});

test("a stop from the customer's app shows up by itself", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  await sendPayment(request, customer, 500);
  await signInAs(page, "analyst");
  await page.goto(`/accounts/${customer}`);
  await expect(page.getByRole("button", { name: "Stop payments" })).toBeVisible();

  await stopPayments(request, customer);
  await expect(page.getByText("The customer, in their app")).toBeVisible({
    timeout: 10_000,
  });
  await expect(
    page.getByRole("button", { name: "Allow payments again" }),
  ).toBeVisible();
});

test("a held payment can't be approved until payments are allowed again", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  const held = await sendPayment(request, customer, 25_000);
  const other = await sendPayment(request, customer, 30_000);
  expect([held.outcome, other.outcome]).toEqual(["hold", "hold"]);
  const approve = page.getByRole("button", { name: "Approve", exact: true });
  const notice = page.getByText("payments are stopped, so this one can't be approved");

  await signInAs(page, "analyst");
  await page.goto(`/transactions/${held.decision_id}`);
  await page.getByRole("link", { name: "Go to case" }).click();
  await expect(approve).toBeEnabled();
  const casePage = page.url();
  await expect(notice).toHaveCount(0);

  // The customer stops their payments while someone is about to approve this one.
  await approve.click();
  await stopPayments(request, customer);
  await page.getByRole("button", { name: "Approve payment" }).click();
  await expect(
    page.getByText("Reject this one, or allow payments again first."),
  ).toBeVisible();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(notice).toBeVisible();
  await expect(approve).toBeDisabled();

  // Rejecting still works.
  await page.goto(`/transactions/${other.decision_id}`);
  await page.getByRole("link", { name: "Go to case" }).click();
  await expect(notice).toBeVisible();
  await page.getByRole("button", { name: "Reject", exact: true }).click();
  await page.getByRole("button", { name: "Reject payment" }).click();
  await expect(page.getByText(/Rejected by e2e-analyst/)).toBeVisible();
  await expect(notice).toHaveCount(0);

  await page.goto(casePage);
  await page.getByRole("link", { name: "the customer's account page" }).click();
  await page.getByRole("button", { name: "Allow payments again" }).click();
  await page.getByLabel("How did you check?").fill("They came to the branch.");
  await page.getByRole("button", { name: "Allow payments", exact: true }).click();
  await dialogSaved(page);
  await expect(page.getByText("They came to the branch.")).toBeVisible();

  await page.goto(casePage);
  await approve.click();
  await page.getByRole("button", { name: "Approve payment" }).click();
  await expect(page.getByText(/Approved by e2e-analyst/)).toBeVisible();
});

test("Results keeps payments blocked by a stop apart", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  await stopPayments(request, customer);
  const { decision_id } = await sendPayment(request, customer, 700);
  await reportPayment(request, decision_id, "fraud");

  await signInAs(page, "analyst");
  await page.goto("/results?range=24h");
  const line = page.getByText(/because the customer had stopped their payments/);
  await expect(line).toContainText(/marked as fraud/);
  await line.getByRole("link").click();
  await expect(page).toHaveURL("/accounts?show=stopped");
  await expect(rowFor(page, customer)).toBeVisible();
});
