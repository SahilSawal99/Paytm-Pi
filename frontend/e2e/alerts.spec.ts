import { expect, type Locator, test } from "@playwright/test";

import { signInAs } from "./helpers";
import { E2E_USERS } from "./users";

const NOT_RUNNING = "Nothing is looking for new alerts right now";

/** On a phone it is below the title, and otherwise in a column of its own. */
const slackStatus = (row: Locator, name: string) =>
  row.getByText(name, { exact: true }).filter({ visible: true });

test("staff see each alert, whether Slack got it, and what it is about", async ({
  page,
}) => {
  await signInAs(page, "analyst");
  // As the link in a Slack message.
  await page.goto("/alerts");
  await expect(page.getByText(NOT_RUNNING)).toBeVisible();

  // Newest first, below the row with the names of the columns.
  const [, killSwitch, waiting, many] = await page.getByRole("row").all();
  await expect(killSwitch).toContainText("Kill switch used");
  await expect(killSwitch).toContainText("The account IDs end in _app, taff.");
  await expect(killSwitch).toContainText(
    "e2e_alert_by_app stopped by the customer",
  );
  await expect(killSwitch).toContainText(
    `e2e_alert_by_staff stopped by ${E2E_USERS.analyst.email}`,
  );
  await expect(slackStatus(killSwitch, "Sent")).toBeVisible();

  await expect(waiting).toContainText("Nobody has taken 2 of them.");
  await expect(slackStatus(waiting, "Waiting to be sent")).toBeVisible();

  await expect(many).toContainText(
    "24 of 200 paying customers (12%). Usually 2%.",
  );
  await expect(slackStatus(many, "Not sent")).toBeVisible();

  await killSwitch.getByRole("link", { name: "e2e_alert_by_app" }).click();
  await expect(
    page.getByRole("heading", { name: "e2e_alert_by_app" }),
  ).toBeVisible();
  await expect(page.getByText("Payments stopped").first()).toBeVisible();
});

test("an alert leads to the rule and the cases behind it", async ({ page }) => {
  await signInAs(page, "analyst");
  await page
    .getByRole("navigation", { name: "Main" })
    .getByRole("link", { name: "Alerts" })
    .click();
  await page.getByLabel("Show").selectOption("Many payments stopped");
  await expect(page).toHaveURL(/kind=many_stopped/);
  await expect(page.getByRole("row")).toHaveCount(2);
  await page.getByRole("link", { name: "Rule “High amount”" }).click();
  await expect(
    page.getByRole("heading", { name: "High amount" }),
  ).toBeVisible();

  await page.goBack();
  await page.getByRole("link", { name: "Open cases" }).click();
  await expect(page.getByRole("heading", { name: "Cases" })).toBeVisible();
});

test("an alert says who changed a rule, and what became of it", async ({
  page,
}) => {
  await signInAs(page, "analyst");
  await page.goto("/alerts");
  await page.getByLabel("Show").selectOption("Rule changed without approval");
  await expect(page.getByRole("row")).toHaveCount(2);
  await expect(page.getByRole("row").nth(1)).toContainText(
    `Rule “Too many payments” changed by ${E2E_USERS.admin.email}, approved`,
  );
  await page.getByLabel("Show").selectOption("Rule change waiting");
  await expect(page.getByRole("row").nth(1)).toContainText(
    `Rule “Too many payments” asked by ${E2E_USERS.admin.email}, withdrawn`,
  );
  await page.getByRole("link", { name: "Rule “Too many payments”" }).click();
  await expect(
    page.getByRole("heading", { name: "Too many payments" }),
  ).toBeVisible();
  await expect(page.getByText("“Fewer false alarms”")).toBeVisible();
});

test("alerts fit on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 });
  await signInAs(page, "analyst");
  await page.goto("/alerts");
  const row = page.getByRole("row").filter({ hasText: "Cases waiting" });
  await expect(slackStatus(row, "Waiting to be sent")).toBeInViewport({
    ratio: 1,
  });
  const table = page.getByRole("table");
  const hidden = await table.evaluate(
    ({ parentElement: box }) => box!.scrollWidth - box!.clientWidth,
  );
  expect(hidden).toBe(0);
});

test("without alerts, and when they can't be loaded", async ({ page }) => {
  const nothing = { items: [], total: 0, page: 1, page_size: 25 };
  await signInAs(page, "analyst");
  await page.route("**/api/alerts", (route) =>
    route.fulfill({ json: { ...nothing, running: true } }),
  );
  await page.goto("/alerts");
  await expect(page.getByText("No alerts yet.")).toBeVisible();
  await expect(page.getByText(NOT_RUNNING)).toBeHidden();

  await page.route("**/api/alerts", (route) => route.abort());
  await page.reload();
  const again = page.getByRole("button", { name: "Try again" });
  await expect(again).toBeVisible();
  await page.unroute("**/api/alerts");
  await again.click();
  await expect(
    page.getByRole("link", { name: "e2e_alert_by_app" }),
  ).toBeVisible();
});
