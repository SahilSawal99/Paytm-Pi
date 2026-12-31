import { randomUUID } from "node:crypto";

import { expect, type Locator, type Page, test } from "@playwright/test";

import { newCustomer, reportPayment, sendPayment, signInAs } from "./helpers";
import { E2E_API_KEY, E2E_API_URL } from "./users";

const compared = (page: Page) =>
  page.getByRole("region", { name: "Comparison of limits" });

/** The line for one limit. */
const line = (page: Page, limit: string) =>
  compared(page)
    .getByRole("row")
    .filter({ has: page.locator("td:first-child", { hasText: limit }) });

const titles = (page: Page) => compared(page).getByRole("columnheader");

async function fillOthers(page: Page, ...limits: string[]) {
  const boxes = compared(page).getByLabel(/^Other limit/);
  await expect(boxes).toHaveCount(6);
  for (let place = 0; place < 6; place++) {
    await boxes.nth(place).fill(limits[place] ?? "");
  }
}

const value = (condition: Locator) => condition.getByLabel("Value");

test("an admin compares limits for a draft rule and uses one", async ({
  page,
  request,
}) => {
  // Between ₹8,600 and ₹8,700, where no other test pays.
  for (const [rupees, fraud] of [
    [8_610, true],
    [8_620, false],
    [8_630, true],
  ] as const) {
    const { decision_id } = await sendPayment(request, newCustomer(), rupees);
    if (fraud) await reportPayment(request, decision_id, "fraud");
  }

  await signInAs(page, "admin");
  await page.goto("/rules/new");
  await page.getByRole("button", { name: "Compare limits" }).click();
  await expect(
    page.getByText("Correct the conditions above first."),
  ).toBeVisible();

  await page.getByLabel("Decision", { exact: true }).selectOption("hold");
  const amount = page.getByRole("group", { name: "Condition 1" });
  await value(amount).fill("8650");
  await page.getByRole("button", { name: "Add condition" }).click();
  const below = page.getByRole("group", { name: "Condition 2" });
  await below.getByLabel("Comparison").selectOption("lt");
  await value(below).fill("8,700");

  // It starts with limits around the rule's own.
  await page.getByRole("button", { name: "Compare limits" }).click();
  await expect(compared(page).getByLabel("Other limit 1")).toHaveValue("2160");
  await expect(line(page, "₹8,650")).toContainText("Current");
  await expect(line(page, "₹8,650")).toContainText("No change");

  await fillOthers(page, "8615", "8605");
  await page.getByRole("button", { name: "Compare these" }).click();
  await expect(compared(page).getByRole("row")).toHaveCount(4);
  await expect(titles(page)).toHaveText([
    "at least",
    "Fraud stopped",
    "Genuine stopped",
    "Cases",
    "Use",
  ]);
  await expect(line(page, "₹8,605").getByRole("cell")).toHaveText([
    "₹8,605",
    "+2+₹17,240",
    "+1+₹8,620",
    "+3",
    "Use this limit",
  ]);
  await expect(line(page, "₹8,615").getByRole("cell")).toHaveText([
    "₹8,615",
    "+1+₹8,630",
    "+1+₹8,620",
    "+2",
    "Use this limit",
  ]);

  // It goes in the form, and the comparison stays right.
  await page.getByRole("button", { name: "Use this limit: ₹8,605" }).click();
  await expect(value(amount)).toHaveValue("8605");
  await expect(compared(page).getByRole("status")).toHaveText(
    "₹8,605 is in the form above, but it isn't saved yet.",
  );
  await expect(
    page.getByRole("button", { name: "In the form: ₹8,605" }),
  ).toBeFocused();
  await expect(
    page.getByText("You've changed something since this comparison."),
  ).toBeHidden();
  // The first one can be put back.
  await page.getByRole("button", { name: "Use this limit: ₹8,650" }).click();
  await expect(value(amount)).toHaveValue("8650");
  await expect(compared(page).getByRole("status")).toBeEmpty();

  // The other number of the rule. Its first limit is what kept the payments out.
  await page
    .getByLabel("Number to compare")
    .selectOption("Payment amount, less than ₹8,700");
  await expect(titles(page).first()).toHaveText("less than");
  await expect(line(page, "₹8,700")).toContainText("Current");

  // A stricter decision, or another one, has other results.
  await page.getByLabel("Decision", { exact: true }).selectOption("challenge");
  await expect(
    page.getByText("You've changed something since this comparison."),
  ).toBeVisible();
  await page
    .getByLabel("Number to compare")
    .selectOption("Payment amount, at least ₹8,650");
  await expect(titles(page).first()).toHaveText("at least");
  await fillOthers(page, "8605");
  await page.getByRole("button", { name: "Compare these" }).click();
  await expect(titles(page)).toHaveText([
    "at least",
    "Fraud checked",
    "Genuine checked",
    "Use",
  ]);
  await expect(line(page, "₹8,605").getByRole("cell")).toHaveText([
    "₹8,605",
    "+2",
    "+1",
    "Use this limit",
  ]);
  await expect(compared(page)).toContainText(
    "those payments count as checked, not as stopped",
  );

  // Without its condition, there's nothing left to put a limit in.
  await page.getByRole("button", { name: "Remove condition 2" }).click();
  await amount.getByLabel("Comparison").selectOption("eq");
  await expect(
    page.getByText("You've changed something since this comparison."),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: /Use this/ })).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Compare limits" }),
  ).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Run test" })).toBeVisible();
});

test("an analyst compares limits for a saved rule", async ({ page }) => {
  await signInAs(page, "analyst");
  await page.goto("/rules");
  await page.getByRole("link", { name: "High amount" }).click();

  // How much fraud there is depends on the other tests.
  let fraud = 3;
  await page.route("**/api/rules/limits", async (route) => {
    const response = await route.fetch();
    const result = await response.json();
    await route.fulfill({ json: { ...result, fraud_payments: fraud } });
  });
  await page.getByRole("button", { name: "Compare limits" }).click();
  await expect(compared(page)).toContainText(
    "Payment amount, at least ₹50,000",
  );
  await expect(compared(page).getByRole("row")).toHaveCount(8);
  await expect(line(page, "₹1,00,000")).toBeVisible();
  await expect(compared(page)).toContainText(
    "Only 3 fraud payments in this period, so these differences may be chance. A longer time range may say more.",
  );
  await expect(page.getByRole("button", { name: /Use this/ })).toHaveCount(0);

  await fillOthers(page, "a lot", "20000");
  await page.getByRole("button", { name: "Compare these" }).click();
  await expect(compared(page)).toContainText("Enter an amount, such as 20000.");
  await expect(compared(page).getByRole("row")).toHaveCount(8);
  await fillOthers(page);
  await expect(compared(page)).toContainText("Enter at least one limit.");

  fraud = 10;
  await fillOthers(page, "20,000.50");
  await page.keyboard.press("Enter");
  await expect(compared(page).getByRole("row")).toHaveCount(3);
  await expect(line(page, "₹20,000.50")).toBeVisible();
  await expect(compared(page)).not.toContainText("may be chance");

  // A test takes the place of the comparison.
  await page.getByRole("button", { name: "Run test" }).click();
  await expect(page.getByRole("region", { name: "Test result" })).toBeVisible();
  await expect(compared(page)).toHaveCount(0);
});

test("a rule for logins shows how many would match", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  for (let count = 0; count < 3; count++) {
    const response = await request.post(`${E2E_API_URL}/v1/decisions`, {
      headers: { "X-API-Key": E2E_API_KEY, "Idempotency-Key": randomUUID() },
      data: {
        type: "login",
        customer_id: customer,
        device_id: `dev_${customer}`,
        occurred_at: new Date().toISOString(),
        success: false,
      },
    });
    expect(response.status()).toBe(200);
  }
  await signInAs(page, "admin");
  await page.goto("/rules/new");
  await page.getByLabel("Checks").selectOption("login");
  await page.getByLabel("Fact").selectOption("failed_logins_30m");
  await page.getByLabel("Value").fill("2");
  await page.getByRole("button", { name: "Compare limits" }).click();
  await expect(titles(page)).toHaveText([
    "at least",
    "Would match",
    "Decisions changed",
    "Use",
  ]);
  await expect(line(page, "3").getByRole("cell")).toHaveText([
    "3",
    /^[1-9]/,
    /^[1-9]/,
    "Use this limit",
  ]);
  await expect(compared(page)).not.toContainText("fraud");
});

test("a rule without a limit can only be tested", async ({ page }) => {
  await signInAs(page, "analyst");
  await page.goto("/rules");
  await page.getByRole("link", { name: "Confirmed mule" }).click();
  await expect(page.getByRole("button", { name: "Run test" })).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Compare limits" }),
  ).toHaveCount(0);
});
