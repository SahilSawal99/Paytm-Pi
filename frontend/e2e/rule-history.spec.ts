import { expect, type Page, test } from "@playwright/test";

import {
  newCustomer,
  reportPayment,
  rowFor,
  sendPayment,
  signInAs,
} from "./helpers";

const VERSIONS = "**/api/rules/*/versions";

const card = (page: Page) =>
  page
    .locator("[data-slot=card]")
    .filter({ has: page.getByRole("heading", { name: "History" }) });

/** One version's line in the history. */
const line = (page: Page, version: number) =>
  card(page)
    .getByRole("row")
    .filter({
      has: page.locator("td:first-child", {
        hasText: new RegExp(`^${version}(Current)?$`),
      }),
    });

const cells = (page: Page, version: number) =>
  line(page, version).getByRole("cell");

async function save(page: Page) {
  await page.getByRole("button", { name: "Save rule" }).click();
  await expect(page).toHaveURL("/rules");
}

test("an admin sees how each version did, and goes back to one", async ({
  page,
  request,
}) => {
  const rupees = 9_417; // used by no other test
  const name = `History ${newCustomer()}`;
  await signInAs(page, "admin");
  await page.goto("/rules/new");
  await page.getByLabel("Name").fill(name);
  await page.getByLabel("Decision", { exact: true }).selectOption("hold");
  await page.getByLabel("Comparison").selectOption("eq");
  await page.getByLabel("Value").fill(String(rupees));
  await expect(card(page)).toHaveCount(0); // a new rule has none
  await save(page);
  const { decision_id } = await sendPayment(request, newCustomer(), rupees);
  await reportPayment(request, decision_id, "fraud");
  await sendPayment(request, newCustomer(), rupees);

  // Another decision, another amount and one more condition.
  await page.getByRole("link", { name }).click();
  await page.getByLabel("Decision", { exact: true }).selectOption("challenge");
  const first = page.getByRole("group", { name: "Condition 1" });
  const second = page.getByRole("group", { name: "Condition 2" });
  await first.getByLabel("Value").fill("9418");
  await page.getByRole("button", { name: "Add condition" }).click();
  await second.getByLabel("Fact").selectOption("payments_10m");
  await second.getByLabel("Value").fill("1");
  await save(page);

  await page.getByRole("link", { name }).click();
  await expect(cells(page, 2).nth(0)).toHaveText("2Current");
  await expect(cells(page, 2).nth(1).getByRole("listitem")).toHaveText([
    "Decision: Hold → Challenge",
    "Payment amount: exactly ₹9,417 → exactly ₹9,418",
    "Condition added: Customer's payments in the last 10 minutes: at least 1",
  ]);
  await expect(cells(page, 2).nth(1)).toContainText("e2e-admin");
  await expect(cells(page, 2).nth(2)).toHaveText("Less than a minute");
  await expect(cells(page, 1).nth(1).getByRole("listitem")).toHaveText([
    "Created",
    "Checks: Payment",
    "Decision: Hold",
    "Payment amount: exactly ₹9,417",
  ]);
  // Fraud, genuine, and still waiting for someone to judge it.
  await expect(cells(page, 1).nth(3)).toHaveText("1");
  await expect(cells(page, 1).nth(4)).toHaveText("0");
  await expect(cells(page, 1).nth(5)).toHaveText("1");
  await expect(card(page).getByRole("button")).toHaveCount(1);

  await page.getByRole("button", { name: "Use this version: 1" }).click();
  await expect(card(page).getByRole("status")).toHaveText(
    "Version 1 is in the form above, but it isn't saved yet.",
  );
  await expect(
    page.getByRole("button", { name: "In the form: 1" }),
  ).toBeFocused();
  await expect(page.getByLabel("Decision", { exact: true })).toHaveValue(
    "hold",
  );
  await expect(second).toHaveCount(0);
  await expect(first.getByLabel("Comparison")).toHaveValue("eq");
  await expect(first.getByLabel("Value")).toHaveValue("9417");
  // And back to how it is now.
  await page.getByRole("button", { name: "Use this version: 2" }).click();
  await expect(second.getByLabel("Value")).toHaveValue("1");
  await expect(card(page).getByRole("status")).toBeEmpty();
  await page.getByRole("button", { name: "Use this version: 1" }).click();
  await save(page);
  expect((await sendPayment(request, newCustomer(), rupees)).outcome).toBe(
    "hold",
  );

  await rowFor(page, name).getByRole("switch").click();
  await page.getByRole("button", { name: "Turn off" }).click();
  await expect(rowFor(page, name).getByRole("switch")).not.toBeChecked();
  await page.getByRole("link", { name }).click();
  await expect(cells(page, 4).nth(1).getByRole("listitem")).toHaveText([
    "Turned off",
  ]);
  await expect(cells(page, 4).nth(2)).toHaveText("Off");
  await expect(cells(page, 3).nth(1).getByRole("listitem")).toHaveText([
    "Decision: Challenge → Hold",
    "Payment amount: exactly ₹9,418 → exactly ₹9,417",
    "Condition removed: Customer's payments in the last 10 minutes: at least 1",
    "Same as version 1",
  ]);
  // Only version 2 decided in another way.
  await expect(card(page).getByRole("button")).toHaveText(["Use this version"]);

  await page.goto("/audit?category=rule");
  await expect(
    page.getByText(
      `Edited rule “${name}”. Decision: Challenge → Hold; Payment amount: exactly ₹9,418 → exactly ₹9,417; Condition removed:`,
    ),
  ).toBeVisible();
});

test("a version for other events can be put back in the form", async ({
  page,
}) => {
  const name = `Other events ${newCustomer()}`;
  await signInAs(page, "admin");
  await page.goto("/rules/new");
  await page.getByLabel("Name").fill(name);
  await page.getByLabel("Value").fill("99,99,999.50");
  await save(page);
  await page.getByRole("link", { name }).click();
  await page.getByLabel("Checks", { exact: true }).selectOption("login");
  await page.getByLabel("Fact").selectOption("failed_logins_30m");
  await page.getByLabel("Value").fill("77");
  await page.getByLabel("Name").fill(`${name} too`);
  await save(page);

  await page.getByRole("link", { name }).click();
  await expect(cells(page, 2).nth(1).getByRole("listitem")).toHaveText([
    `Name: “${name}” → “${name} too”`,
    "Checks: Payment → Login",
    "Condition removed: Payment amount: at least ₹99,99,999.50",
    "Condition added: Customer's failed logins in the last 30 minutes: at least 77",
  ]);
  // Matched, and nothing to say about fraud.
  await expect(cells(page, 2).nth(3)).toHaveText("0");
  await expect(cells(page, 2).nth(4)).toHaveText("–");

  await page.getByRole("button", { name: "Use this version: 1" }).click();
  await expect(page.getByLabel("Checks", { exact: true })).toHaveValue(
    "payment",
  );
  await expect(page.getByLabel("Fact")).toHaveValue("amount_paise");
  await expect(page.getByLabel("Value")).toHaveValue("9999999.50");
  await expect(page.getByLabel("Name")).toHaveValue(`${name} too`);
});

test("an analyst can read a long history", async ({ page }) => {
  await signInAs(page, "analyst");
  await page.goto("/rules");
  let versions = 1;
  await page.route(VERSIONS, async (route) => {
    const [first] = await (await route.fetch()).json();
    const all = Array.from({ length: versions }, (_, place) => ({
      ...first,
      version: versions - place,
      enabled: (versions - place) % 2 === 1,
      on_seconds: (versions - place) % 2 === 1 ? 86_400 * 5 : null,
      changed_by: place === versions - 1 ? null : "someone@riskshield.example",
    }));
    await route.fulfill({ json: all });
  });
  await page.getByRole("link", { name: "Confirmed mule" }).click();
  await expect(cells(page, 1).nth(1).getByRole("listitem").first()).toHaveText(
    "Came with RiskShield",
  );
  await expect(cells(page, 1).nth(1)).toContainText(
    "Payer or payee is a confirmed mule: Yes",
  );
  await expect(card(page).getByRole("button")).toHaveCount(0);

  versions = 14;
  await page.reload();
  await expect(card(page).getByRole("row")).toHaveCount(11);
  await expect(cells(page, 13).nth(2)).toHaveText("5 days");
  await expect(cells(page, 5).nth(1)).toContainText("Turned on");
  await page.getByRole("button", { name: "Show all 14 versions" }).click();
  await expect(card(page).getByRole("row")).toHaveCount(15);
  await expect(cells(page, 1).nth(1)).toContainText("Came with RiskShield");
  await expect(card(page).getByRole("button")).toHaveCount(0);

  // A phone has no room for the columns, so the figures are below each change.
  await expect(page.getByText("On for: 5 days. Fraud: 0.")).toHaveCount(7);
  await expect(
    page.getByText("On for: 5 days. Fraud: 0.").first(),
  ).toBeHidden();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    page.getByText("On for: 5 days. Fraud: 0.").first(),
  ).toBeVisible();
  await expect(page.getByText("Off. Fraud: 0.").first()).toBeVisible();
  await expect(card(page).getByRole("columnheader")).toHaveText([
    "Version",
    "What changed",
  ]);
});

test("the rest of the page works without the history", async ({ page }) => {
  await signInAs(page, "analyst");
  await page.goto("/rules");
  await page.route(VERSIONS, (route) =>
    route.fulfill({ status: 503, json: { detail: "Too slow." } }),
  );
  await page.getByRole("link", { name: "High amount" }).click();
  await expect(card(page).getByRole("alert")).toContainText("Too slow.");
  await expect(page.getByLabel("Value")).toHaveValue("50000");
  await page.getByRole("button", { name: "Run test" }).click();
  await expect(page.getByRole("region", { name: "Test result" })).toBeVisible();

  await page.unroute(VERSIONS);
  await card(page).getByRole("button", { name: "Try again" }).click();
  await expect(cells(page, 1).nth(1)).toContainText("Came with RiskShield");
});
