import { expect, test } from "@playwright/test";

import { newCustomer, rowFor, sendPayment, signInAs } from "./helpers";

test("an admin creates, edits and turns off a rule that really decides", async ({
  page,
  request,
}) => {
  // An exact, unusual amount, so other tests' payments never match.
  const rupees = 7_313;
  const name = `Exact amount ${newCustomer()}`;
  await signInAs(page, "admin");
  await page.getByRole("link", { name: "Rules" }).click();
  await page.getByRole("link", { name: "New rule" }).click();

  await page.getByRole("button", { name: "Save rule" }).click();
  await expect(page.getByText("Enter a name.")).toBeVisible();
  await expect(
    page.getByText("Enter an amount, such as 20000."),
  ).toBeVisible();

  await page.getByLabel("Name").fill(name);
  await page.getByLabel("Decision").selectOption("block");
  await page.getByLabel("Comparison").selectOption("eq");
  await page.getByLabel("Value").fill("7,313.00");
  await page.getByRole("button", { name: "Add condition" }).click();
  const second = page.getByRole("group", { name: "Condition 2" });
  await second.getByLabel("Fact").selectOption("payments_10m");
  await second.getByLabel("Value").fill("1");
  await page.getByRole("button", { name: "Save rule" }).click();

  await expect(page).toHaveURL("/rules");
  const row = rowFor(page, name);
  await expect(row).toContainText("Payment amount: exactly ₹7,313");
  await expect(row).toContainText("Block");
  expect((await sendPayment(request, newCustomer(), rupees)).outcome).toBe(
    "block",
  );

  await row.getByRole("link", { name }).click();
  await expect(page.getByText("Version 1")).toBeVisible();
  await expect(page.getByLabel("Value").first()).toHaveValue("7313");
  await page.getByLabel("Decision").selectOption("hold");
  await page.getByRole("button", { name: "Save rule" }).click();
  await expect(row).toContainText("Hold");
  expect((await sendPayment(request, newCustomer(), rupees)).outcome).toBe(
    "hold",
  );

  const toggle = row.getByRole("switch");
  await expect(toggle).toHaveAttribute("data-state", "checked");
  await toggle.click();
  await page.getByRole("button", { name: "Turn off" }).click();
  await expect(toggle).not.toBeChecked();
  await expect(toggle).toHaveAttribute("data-state", "unchecked");
  expect((await sendPayment(request, newCustomer(), rupees)).outcome).toBe(
    "allow",
  );

  await page.getByRole("link", { name: "Audit log" }).click();
  await page.getByLabel("Show").selectOption("rule");
  await expect(page.getByText(`Created rule “${name}”`)).toBeVisible();
  await expect(
    page.getByText(`Edited rule “${name}”. Decision: Block → Hold`),
  ).toBeVisible();
  await expect(page.getByText(`Turned off rule “${name}”`)).toBeVisible();
});

test("saving over someone else's edit is refused", async ({
  page,
  browser,
}) => {
  const name = `Shared ${newCustomer()}`;
  await signInAs(page, "admin");
  await page.goto("/rules/new");
  await page.getByLabel("Name").fill(name);
  await page.getByLabel("Value").fill("9999999");
  await page.getByRole("button", { name: "Save rule" }).click();
  await page.getByRole("link", { name }).click();
  await expect(page.getByLabel("Name")).toHaveValue(name);

  const other = await browser.newPage();
  await signInAs(other, "admin");
  await other.goto(page.url());
  await other.getByLabel("Value").fill("8888888");
  await other.getByRole("button", { name: "Save rule" }).click();
  await expect(other).toHaveURL("/rules");
  await other.close();

  await page.getByLabel("Value").fill("7777777");
  await page.getByRole("button", { name: "Save rule" }).click();
  await expect(
    page.getByText("This rule was changed after you opened it."),
  ).toBeVisible();
});

test("changing what a rule checks drops facts it can't use", async ({
  page,
}) => {
  await signInAs(page, "admin");
  await page.goto("/rules/new");
  await expect(page.getByLabel("Fact")).toHaveValue("amount_paise");
  await page.getByLabel("Checks").selectOption("login");
  await expect(page.getByLabel("Fact")).toHaveValue("device_age_hours");
  await expect(page.getByText("Payment amount")).toBeHidden();
});

test("a yes or no fact is compared with yes or no", async ({
  page,
  request,
}) => {
  const rupees = 6_151; // used by no other test
  const name = `Yes or no ${newCustomer()}`;
  await signInAs(page, "admin");
  await page.goto("/rules/new");
  await page.getByLabel("Name").fill(name);
  await page.getByLabel("Comparison").selectOption("eq");
  await page.getByLabel("Value").fill(String(rupees));
  await page.getByRole("button", { name: "Add condition" }).click();
  const second = page.getByRole("group", { name: "Condition 2" });
  await second.getByLabel("Value").fill("5");
  await second.getByLabel("Fact").selectOption("confirmed_mule");
  await expect(second.getByLabel("Comparison")).toBeHidden();
  await expect(second.getByLabel("Value")).toHaveValue("1");

  // A number typed for one kind of fact is never kept for another.
  await second.getByLabel("Fact").selectOption("passed_on_percent_24h");
  await expect(second.getByLabel("Value")).toHaveValue("");
  await expect(second.getByLabel("Comparison")).toHaveValue("gte");
  await second.getByLabel("Fact").selectOption("confirmed_mule");
  await second.getByLabel("Value").selectOption("No");
  await page.getByRole("button", { name: "Save rule" }).click();

  await expect(page).toHaveURL("/rules");
  await expect(rowFor(page, name)).toContainText(
    "Payer or payee is a confirmed mule: No",
  );
  const { outcome } = await sendPayment(request, newCustomer(), rupees);
  expect(outcome).toBe("challenge");

  await page.getByRole("link", { name }).click();
  await expect(second.getByLabel("Value")).toHaveValue("0");
});

test("an analyst can read rules but not change them", async ({ page }) => {
  await signInAs(page, "analyst");
  await expect(page.getByRole("link", { name: "Audit log" })).toBeHidden();
  await page.getByRole("link", { name: "Rules" }).click();
  await expect(rowFor(page, "High amount")).toContainText("On");
  await expect(page.getByRole("switch")).toHaveCount(0);
  await expect(page.getByRole("link", { name: "New rule" })).toBeHidden();

  await page.getByRole("link", { name: "High amount" }).click();
  await expect(page.getByLabel("Name")).toBeDisabled();
  await expect(page.getByRole("button", { name: "Save rule" })).toBeHidden();
  for (const path of ["/rules/new", "/audit"]) {
    await page.goto(path);
    await expect(page.getByText("Admins only")).toBeVisible();
  }
});

test("the rule for unusual amounts is explained, and can be edited", async ({
  page,
}) => {
  await signInAs(page, "admin");
  await page.goto("/rules");
  const rule = page.getByRole("row", { name: /Unusual amount to a new payee/ });
  await expect(rule).toContainText("Payee is new to this customer: Yes");
  await expect(rule).toContainText("at least ₹10,000");
  await expect(rule).toContainText("compared with largest payment: at least 2 times");

  await rule.getByRole("link").click();
  const third = page.getByRole("group", { name: "Condition 3" });
  await expect(third.getByLabel("Value")).toHaveValue("2");
  await third.getByLabel("Value").fill("two");
  await page.getByRole("button", { name: "Save rule" }).click();
  await expect(
    page.getByText("Enter a number, such as 2 or 2.5."),
  ).toBeVisible();
  // Not saved, because other tests use this rule.
  await third.getByLabel("Value").fill("2.5");
  await expect(
    page.getByText("Enter a number, such as 2 or 2.5."),
  ).toBeHidden();
});
