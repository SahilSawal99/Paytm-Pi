import { expect, test } from "@playwright/test";

import { newCustomer, sendPayment, signInAs, stopPayments } from "./helpers";

test("a stopped customer's payments are blocked, and held ones can't be approved", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  const held = await sendPayment(request, customer, 25_000);
  expect(held.outcome).toBe("hold");
  await stopPayments(request, customer);
  const blocked = await sendPayment(request, customer, 500);
  expect(blocked.outcome).toBe("block");

  await signInAs(page, "analyst");
  await page.goto(`/transactions/${blocked.decision_id}`);
  await expect(
    page.getByRole("heading", { name: "Payment of ₹500" }),
  ).toBeVisible();
  await expect(page.getByText("Payments stopped by the customer")).toBeVisible();
  await expect(page.getByRole("link", { name: "Go to case" })).toBeHidden();

  await page.goto(`/transactions/${held.decision_id}`);
  await page.getByRole("link", { name: "Go to case" }).click();
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await page.getByRole("button", { name: "Approve payment" }).click();
  await expect(
    page.getByText("This customer's payments are stopped."),
  ).toBeVisible();
  await expect(page.getByText(/Approved by/)).toBeHidden();

  await page.reload();
  await page.getByRole("button", { name: "Reject", exact: true }).click();
  await page.getByRole("button", { name: "Reject payment" }).click();
  await expect(page.getByText(/Rejected by e2e-analyst/)).toBeVisible();
});
