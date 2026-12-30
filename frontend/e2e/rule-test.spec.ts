import { expect, test } from "@playwright/test";

import { newCustomer, reportPayment, sendPayment, signInAs } from "./helpers";

test("an admin tests a draft rule, adjusts it, then saves it switched off", async ({
  page,
  request,
}) => {
  const rupees = 8_427; // used by no other test
  const customer = newCustomer();
  await sendPayment(request, customer, rupees);
  const missed = await sendPayment(request, customer, rupees);
  await reportPayment(request, missed.decision_id, "fraud");

  await signInAs(page, "admin");
  await page.goto("/rules/new");
  await page.getByRole("button", { name: "Run test" }).click();
  await expect(
    page.getByText("Correct the conditions above first."),
  ).toBeVisible();
  await expect(
    page.getByText("Enter an amount, such as 20000."),
  ).toBeVisible();
  await expect(page.getByText("Enter a name.")).toBeHidden();

  await page.getByLabel("Comparison").selectOption("eq");
  await page.getByLabel("Value").fill(String(rupees));
  await page.getByLabel("Decision", { exact: true }).selectOption("hold");
  await page.getByRole("button", { name: "Run test" }).click();
  const result = page.getByRole("region", { name: "Test result" });
  await expect(result).toContainText(/Would match\s*2/);
  await expect(result).toContainText(/Cases to review\s*\+2/);
  await expect(result).toContainText("₹16,854");
  await expect(result.getByRole("link", { name: customer })).toHaveCount(2);
  await expect(result).toContainText(/Fraud\s*1\s*Genuine\s*1/);
  await expect(result).toContainText(
    "would have stopped 1 fraudulent payment worth ₹8,427, and 1 genuine payment worth ₹8,427.",
  );

  // An old result is never mistaken for the edited rule's.
  await page.getByLabel("Decision", { exact: true }).selectOption("challenge");
  await expect(
    page.getByText("You've changed something since this test."),
  ).toBeVisible();
  await page.getByRole("button", { name: "Run test" }).click();
  await expect(result).toContainText(/Cases to review\s*0/);
  await expect(result).not.toContainText("would have stopped");
  await expect(
    page.getByText("You've changed something since this test."),
  ).toBeHidden();

  const name = `Tested ${customer}`;
  await page.getByLabel("Name").fill(name);
  await page.getByLabel("Turn this rule on when it's saved").uncheck();
  await page.getByRole("button", { name: "Save rule" }).click();
  await expect(page).toHaveURL("/rules");

  // Switched off, it decides nothing, but testing it includes the newest event.
  const { outcome } = await sendPayment(request, customer, rupees);
  expect(outcome).toBe("allow");
  await page.getByRole("link", { name }).click();
  await page.getByRole("button", { name: "Run test" }).click();
  await expect(result).toContainText(/Would match\s*3/);
});

test("an analyst can test a saved rule", async ({ page, request }) => {
  await sendPayment(request, newCustomer(), 52_000);
  await signInAs(page, "analyst");
  await page.goto("/rules");
  await page.getByRole("link", { name: "High amount" }).click();
  await page.getByRole("button", { name: "Run test" }).click();
  await expect(
    page.getByText("Every matching event already had this decision"),
  ).toBeVisible();
});
