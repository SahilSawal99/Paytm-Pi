import { expect, test } from "@playwright/test";

import { newCustomer, rowFor, sendPayment, signInAs } from "./helpers";

test("an analyst reviews a held payment from arrival to approval", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  await signInAs(page, "analyst");
  await page.getByRole("link", { name: "Transactions" }).click();
  await page.getByLabel("Customer ID starts with").fill(customer);
  await page.getByRole("button", { name: "Search" }).click();
  await expect(
    page.getByText("No transactions match these filters."),
  ).toBeVisible();

  // It appears without a reload.
  expect((await sendPayment(request, customer, 25_000)).outcome).toBe("hold");
  const row = rowFor(page, customer);
  await expect(row).toContainText("₹25,000", { timeout: 10_000 });
  await expect(row).toContainText("Hold");

  await row.getByRole("link").click();
  await expect(
    page.getByRole("heading", { name: "Payment of ₹25,000" }),
  ).toBeVisible();
  await expect(page.getByText("New device, large amount")).toBeVisible();
  await expect(
    page.getByText("Device first used less than an hour ago, amount ₹25,000"),
  ).toBeVisible();

  await page.getByRole("link", { name: "Go to case" }).click();
  await page.getByLabel("Add a note").fill("Called the customer.\nAll fine.");
  await page.getByRole("button", { name: "Add note" }).click();
  await expect(page.getByText("Called the customer.")).toBeVisible();
  await expect(page.getByLabel("Add a note")).toHaveValue("");

  // Cancel changes nothing.
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("button", { name: "Approve", exact: true })).toBeVisible();

  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await page.getByRole("button", { name: "Approve payment" }).click();
  await expect(page.getByText(/Approved by e2e-analyst/)).toBeVisible();
  await expect(page.getByText(/e2e-analyst\S+ approved its case/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve", exact: true })).toBeHidden();
  await expect(page.getByRole("button", { name: "Reject", exact: true })).toBeHidden();

  await page.getByRole("link", { name: "Cases", exact: true }).first().click();
  await page.getByLabel("Status").selectOption("approved");
  await expect(rowFor(page, customer)).toBeVisible();
  await page.getByLabel("Status").selectOption("open");
  await expect(rowFor(page, customer)).toBeHidden();
});

test("a case someone else resolved first says so", async ({
  page,
  request,
  browser,
}) => {
  const customer = newCustomer();
  const { decision_id } = await sendPayment(request, customer, 30_000);
  await signInAs(page, "analyst");
  await page.goto(`/transactions/${decision_id}`);
  await page.getByRole("link", { name: "Go to case" }).click();
  await page.getByRole("button", { name: "Reject", exact: true }).click();

  const other = await browser.newPage();
  await signInAs(other, "admin");
  await other.goto(page.url());
  await other.getByRole("button", { name: "Approve", exact: true }).click();
  await other.getByRole("button", { name: "Approve payment" }).click();
  await expect(other.getByText(/Approved by e2e-admin/)).toBeVisible();

  await page.getByRole("button", { name: "Reject payment" }).click();
  await expect(page.getByText(/Approved by e2e-admin/)).toBeVisible();
  await other.close();
});

test("transactions page through results and keep filters in the address", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  for (let count = 0; count < 27; count++) {
    // Separate customers, so the "too many payments" rule stays out of it.
    await sendPayment(request, `${customer}_${count}`, 100);
  }
  await signInAs(page, "analyst");
  await page.goto(`/transactions?customer=${customer}`);
  await expect(page.getByText("1–25 of 27")).toBeVisible();
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByText("26–27 of 27")).toBeVisible();
  await expect(page.getByRole("button", { name: "Next" })).toBeDisabled();

  await page.reload();
  await expect(page.getByText("26–27 of 27")).toBeVisible();
  await page.goBack();
  await expect(page.getByText("1–25 of 27")).toBeVisible();

  await page.getByLabel("Decision").selectOption("block");
  await expect(
    page.getByText("No transactions match these filters."),
  ).toBeVisible();
  await page.goto(`/transactions?customer=${customer}&page=9`);
  await page.getByRole("button", { name: "Go to the first page" }).click();
  await expect(page.getByText("1–25 of 27")).toBeVisible();
});

test("overview counts real events", async ({ page, request }) => {
  await sendPayment(request, newCustomer(), 100);
  await signInAs(page, "analyst");
  const total = page.getByText("Total events").locator("../../..");
  await expect(total).toContainText(/[1-9]/);
  await page.getByLabel("Time range").selectOption("all");
  await expect(page).toHaveURL("/?range=all");

  // Made up, because other tests open and close cases at the same time.
  const cases = page.getByText("Open cases").locator("../../..");
  const real = await page.request.get("/api/overview?range=all");
  const known = await real.json();
  expect(known.waiting_customers).toBeLessThanOrEqual(known.open_cases);
  let waiting = {};
  await page.route("**/api/overview?*", (route) =>
    route.fulfill({ json: { ...known, ...waiting } }),
  );
  for (const [open_cases, waiting_customers, text] of [
    [17, 12, "17From 12 customers, at any time."],
    [2, 1, "2From 1 customer, at any time."],
    [0, 0, "0From any time."],
  ] as const) {
    waiting = { open_cases, waiting_customers };
    await page.reload();
    await expect(cases).toContainText(text);
  }
  await page.getByRole("link", { name: "Review cases" }).click();
  await expect(page).toHaveURL("/cases");
});

for (const path of ["/", "/transactions", "/cases", "/accounts", "/rules", "/results", "/audit"]) {
  test(`${path} explains a failed load and recovers`, async ({ page }) => {
    await signInAs(page, "admin");
    await page.route(/\/api\//, (route) =>
      route.fulfill({ status: 500, body: "Internal Server Error" }),
    );
    await page.goto(path);
    await expect(
      page.getByText("RiskShield isn't responding."),
    ).toBeVisible();
    await page.unrouteAll();
    await page.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByText("RiskShield isn't responding.")).toBeHidden();
  });
}

test("unknown IDs say so", async ({ page }) => {
  await signInAs(page, "admin");
  const id = "00000000-0000-7000-8000-000000000000";
  for (const [path, message] of [
    [`/transactions/${id}`, "This transaction doesn't exist."],
    ["/cases/not-an-id", "This case doesn't exist."],
    ["/accounts/nobody", "No event has mentioned this account."],
    ["/accounts/not%20an%20id", "No event has mentioned this account."],
    [`/rules/${id}`, "This rule doesn't exist."],
    ["/nowhere", "This page doesn't exist"],
  ]) {
    await page.goto(path);
    await expect(page.getByText(message)).toBeVisible();
  }
});

test("an ended session goes back to login", async ({ page, context }) => {
  await signInAs(page, "analyst");
  await page.getByRole("link", { name: "Cases", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Cases" })).toBeVisible();
  await context.clearCookies();
  await expect(page).toHaveURL("/login", { timeout: 10_000 });
});
