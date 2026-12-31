import { expect, type Page, test as base } from "@playwright/test";

import {
  dialogSaved,
  newCustomer,
  rowFor,
  sendPayment,
  signIn,
  signInAs,
} from "./helpers";
import { E2E_APPROVER } from "./users";

const CHANGES = "**/api/rules/*/changes";

/** Two admins, each in a browser of their own, in which changes to rules need approval. */
const test = base.extend<{ other: Page }>({
  context: async ({ context, baseURL }, provide) => {
    await context.addCookies([needsApproval(baseURL!)]);
    await provide(context);
  },
  other: async ({ browser, baseURL }, provide) => {
    const context = await browser.newContext();
    await context.addCookies([needsApproval(baseURL!)]);
    const page = await context.newPage();
    await page.goto("/login");
    await signIn(page, E2E_APPROVER.email, E2E_APPROVER.password);
    await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
    await provide(page);
    await context.close();
  },
});

const needsApproval = (url: string) => ({
  name: "e2e_rule_approvals",
  value: "on",
  url,
});

const card = (page: Page, title: string | RegExp) =>
  page
    .locator("[data-slot=card]")
    .filter({ has: page.getByRole("heading", { name: title }) });

const waiting = (page: Page) => card(page, "A change waits for approval");

const menu = (page: Page) =>
  page
    .getByRole("navigation", { name: "Main" })
    .getByRole("link", { name: /^Rules/ });

const effect = (page: Page) =>
  page.getByRole("region", { name: "Effect on past events" });

const version = (page: Page, number: number) =>
  card(page, "History")
    .getByRole("row")
    .filter({
      has: page.locator("td:first-child", {
        hasText: new RegExp(`^${number}(Current)?$`),
      }),
    });

const confirm = async (page: Page, button: string) => {
  await page
    .getByRole("alertdialog")
    .getByRole("button", { name: button })
    .click();
  await dialogSaved(page);
};

const open = async (page: Page, name: string) => {
  await page.goto("/rules");
  await page.getByRole("link", { name }).click();
  await expect(page.getByLabel("Name")).toHaveValue(name);
};

/** A rule for an exact amount that no other test sends. */
async function fillIn(page: Page, name: string, rupees: number) {
  await page.goto("/rules/new");
  await page.getByLabel("Name").fill(name);
  await page.getByLabel("Decision", { exact: true }).selectOption("block");
  await page.getByLabel("Comparison").selectOption("eq");
  await page.getByLabel("Value").fill(String(rupees));
}

/** One that's on, without asking anyone. The marks of that are gone too. */
async function addRule(page: Page, other: Page, name: string, rupees: number) {
  await fillIn(page, name, rupees);
  await page.getByLabel("Reason").fill("Needed for this test");
  await page.getByLabel("Apply it now, without approval").check();
  await page.getByRole("button", { name: "Save rule" }).click();
  await expect(page).toHaveURL("/rules");
  await open(other, name);
  await other.getByRole("button", { name: "Approve" }).click();
  await confirm(other, "Approve change");
}

test("a new rule counts once another admin has approved it", async ({
  page,
  other,
  request,
}) => {
  const rupees = 6_113;
  const name = `Needs approval ${newCustomer()}`;
  const customer = newCustomer();
  await sendPayment(request, customer, rupees);
  await signInAs(page, "admin");
  await fillIn(page, name, rupees);
  await page.getByRole("button", { name: "Ask for approval" }).click();
  await expect(page.getByText("Say why you want this change.")).toBeVisible();
  await expect(page.getByLabel("Reason")).toBeFocused();
  await page.getByLabel("Reason").fill("Many reports about this amount");
  await page.getByRole("button", { name: "Ask for approval" }).click();

  await expect(page).toHaveURL("/rules");
  await expect(rowFor(page, name)).toContainText("Change waits");
  await expect(rowFor(page, name).getByRole("switch")).not.toBeChecked();
  expect((await sendPayment(request, newCustomer(), rupees)).outcome).toBe(
    "allow",
  );
  // Whoever asked can't approve it.
  await page.getByRole("link", { name }).click();
  await expect(waiting(page)).toContainText("Many reports about this amount");
  await expect(waiting(page).getByRole("button")).toHaveText(["Withdraw"]);

  await open(other, name);
  await expect(menu(other)).toHaveText(/^Rules\d+ waiting for your decision$/);
  await expect(waiting(other)).toContainText("e2e-admin");
  await expect(waiting(other)).toContainText("Many reports about this amount");
  await expect(waiting(other).getByRole("listitem")).toHaveText([
    "Turned on",
    "Checks: Payment",
    "Decision: Block",
    "Payment amount: exactly ₹6,113",
  ]);
  await expect(effect(other)).toContainText(
    "What the rule would have done with this change",
  );
  await expect(effect(other)).toContainText(/Would match\s*2/);
  await expect(effect(other)).toContainText(customer);
  await expect(waiting(other)).not.toContainText("one person");
  await other.getByRole("button", { name: "Approve" }).click();
  await confirm(other, "Approve change");
  await expect(waiting(other)).toHaveCount(0);
  await expect(version(other, 2)).toContainText("Turned on");
  await expect(version(other, 2)).toContainText(
    "“Many reports about this amount”",
  );
  await expect(version(other, 2)).toContainText("e2e-admin");
  await expect(version(other, 2)).toContainText("Approved by e2e-approver");
  await expect(card(other, "Changes that weren't made")).toHaveCount(0);
  expect((await sendPayment(request, newCustomer(), rupees)).outcome).toBe(
    "block",
  );

  // An edit of the rule, which the form shows once it's approved.
  await open(page, name);
  await page.getByLabel("Decision", { exact: true }).selectOption("challenge");
  await page.getByLabel("Reason").fill("A check is enough");
  await page.getByRole("button", { name: "Ask for approval" }).click();
  await expect(page).toHaveURL("/rules");
  await open(other, name);
  const decision = other.getByLabel("Decision", { exact: true });
  await expect(decision).toHaveValue("block");
  await other.getByRole("button", { name: "Approve" }).click();
  await confirm(other, "Approve change");
  await expect(decision).toHaveValue("challenge");
  expect((await sendPayment(request, newCustomer(), rupees)).outcome).toBe(
    "challenge",
  );

  await page.goto("/audit?category=rule");
  await expect(
    page.getByText(
      `Asked for approval to change rule “${name}”. Turned on. Reason: Many reports about this amount`,
    ),
  ).toBeVisible();
  await expect(
    page.getByText(
      `Approved a change by e2e-admin@riskshield.example to rule “${name}”. Turned on. Reason:`,
    ),
  ).toBeVisible();
});

test("a change is rejected, and another is withdrawn", async ({
  page,
  other,
  request,
}) => {
  const rupees = 6_127;
  const name = `Rejected ${newCustomer()}`;
  await signInAs(page, "admin");
  await addRule(page, other, name, rupees);

  await open(page, name);
  const reason = page.getByLabel("Reason", { exact: false });
  await expect(page.getByText("Reason (optional)")).toBeVisible();
  await page.getByLabel("Category").selectOption({ index: 1 });
  await expect(page.getByRole("button", { name: "Save rule" })).toBeVisible();
  await page.getByLabel("Decision", { exact: true }).selectOption("challenge");
  await reason.fill("Too strict");
  await page.getByRole("button", { name: "Ask for approval" }).click();
  await expect(page).toHaveURL("/rules");
  await expect(rowFor(page, name)).toContainText("Block");

  // One at a time.
  await rowFor(page, name).getByRole("switch").click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toContainText("It has to be decided first.");
  const ask = dialog.getByRole("button", { name: "Ask for approval" });
  await expect(ask).toBeDisabled();
  await dialog.getByLabel("Reason").fill("Or turn it off");
  await ask.click();
  await expect(dialog.getByRole("alert")).toContainText(
    "Another change to this rule is waiting for approval.",
  );
  await dialog.getByRole("button", { name: "Cancel" }).click();

  await open(other, name);
  await expect(waiting(other).getByRole("listitem")).toHaveText([
    "Category: Transaction fraud → Promo abuse",
    "Decision: Block → Challenge",
  ]);
  await other.getByRole("button", { name: "Reject" }).click();
  await other
    .getByRole("alertdialog")
    .getByLabel("Reason")
    .fill("Still\nneeded");
  await confirm(other, "Reject change");
  await expect(waiting(other)).toHaveCount(0);
  expect((await sendPayment(request, newCustomer(), rupees)).outcome).toBe(
    "block",
  );

  await open(page, name);
  await expect(
    page.getByText(
      "e2e-approver rejected the change you asked for: “Still needed”",
    ),
  ).toBeVisible();
  const notMade = card(page, "Changes that weren't made");
  await expect(notMade).toContainText("Decision: Block → Challenge");
  await expect(notMade).toContainText("“Too strict”");
  await expect(notMade).toContainText(
    "Rejected by e2e-approver: “Still needed”",
  );

  await page.getByLabel("Value").fill("6128");
  await reason.fill("Then this");
  await page.getByRole("button", { name: "Ask for approval" }).click();
  await expect(page).toHaveURL("/rules");
  await open(page, name);
  await expect(page.getByText("rejected the change you")).toHaveCount(0);
  await expect(page.getByLabel("Value")).toHaveValue("6127");

  // The other admin wants to approve it, but it's withdrawn just before.
  await open(other, name);
  await other.getByRole("button", { name: "Approve" }).click();
  await page.getByRole("button", { name: "Withdraw" }).click();
  await confirm(page, "Withdraw");
  await expect(waiting(page)).toHaveCount(0);
  await expect(notMade.getByRole("listitem").first()).toContainText(
    "Payment amount: exactly ₹6,127 → exactly ₹6,128",
  );
  await expect(notMade).toContainText("Withdrawn");
  const late = other.getByRole("alertdialog");
  await late.getByRole("button", { name: "Approve change" }).click();
  await expect(late.getByRole("alert")).toHaveText(
    "The person who asked has withdrawn this change.",
  );
  await late.getByRole("button", { name: "Cancel" }).click();
  await expect(waiting(other)).toHaveCount(0);

  await page.goto("/audit?category=rule");
  await expect(
    page.getByText(
      `Rejected a change by e2e-admin@riskshield.example to rule “${name}”. Reason: Still needed`,
    ),
  ).toBeVisible();
  await expect(
    page.getByText(`Withdrew their change to rule “${name}”`),
  ).toBeVisible();
});

test("in an emergency a rule is turned off at once, and approved later", async ({
  page,
  other,
  request,
}) => {
  const rupees = 6_131;
  const name = `Emergency ${newCustomer()}`;
  await signInAs(page, "admin");
  await addRule(page, other, name, rupees);
  await sendPayment(request, newCustomer(), rupees);

  // First as a question to the other admin, who sees what the rule has done.
  await page.goto("/rules");
  const row = rowFor(page, name);
  await row.getByRole("switch").click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toContainText(
    "It stays on until another admin has approved this.",
  );
  await dialog.getByLabel("Reason").fill("No longer needed");
  await confirm(page, "Ask for approval");
  await expect(row).toContainText("Change waits");
  await expect(row.getByRole("switch")).toBeChecked();
  await open(other, name);
  await expect(effect(other)).toContainText(
    "What would have happened without the rule",
  );
  await expect(effect(other)).toContainText(/Matched\s*1/);
  await expect(effect(other).getByRole("row")).toContainText(
    ["Block", "Allow"],
    {
      useInnerText: true,
    },
  );

  // Then it can't wait.
  await row.getByRole("switch").click();
  await dialog.getByLabel("Apply it now, without approval").check();
  await expect(dialog).toContainText("It ends if you save this one.");
  await dialog.getByLabel("Reason").fill("It blocks salaries");
  await confirm(page, "Turn off");
  await expect(row).toContainText("Not approved yet");
  await expect(row).not.toContainText("Change waits");
  await expect(row.getByRole("switch")).not.toBeChecked();
  expect((await sendPayment(request, newCustomer(), rupees)).outcome).toBe(
    "allow",
  );
  await page.getByRole("link", { name }).click();
  const unapproved = card(page, "Version 3 counts without approval");
  await expect(unapproved).toContainText("It blocks salaries");
  await expect(unapproved.getByRole("button")).toHaveCount(0);
  await expect(version(page, 3)).toContainText(
    "Counts without approval so far",
  );
  await expect(card(page, "Changes that weren't made")).toContainText(
    "Ended, because the rule was changed in the meantime",
  );

  await other.goto("/rules");
  await expect(rowFor(other, name)).toContainText("Not approved yet");
  await other.getByRole("link", { name }).click();
  await expect(other.getByRole("button", { name: "Reject" })).toHaveCount(0);
  await other.getByRole("button", { name: "Approve" }).click();
  await confirm(other, "Approve change");
  await expect(card(other, /counts without approval/)).toHaveCount(0);
  await expect(version(other, 3)).toContainText(
    "Approved afterwards by e2e-approver",
  );
  await other.goto("/rules");
  await expect(rowFor(other, name)).toBeVisible();
  await expect(rowFor(other, name)).not.toContainText("Not approved yet");

  await page.goto("/audit?category=rule");
  await expect(
    page.getByText(
      `Turned off rule “${name}” without approval. Reason: It blocks salaries`,
    ),
  ).toBeVisible();
  await expect(
    page.getByText(
      `Approved version 3 of rule “${name}”, which e2e-admin@riskshield.example had applied without approval`,
    ),
  ).toBeVisible();
});

test("what affects no payment is saved at once", async ({ page }) => {
  const name = `Off ${newCustomer()}`;
  await signInAs(page, "admin");
  await fillIn(page, name, 6_143);
  await page.getByLabel("Turn this rule on when it's saved").uncheck();
  await expect(page.getByText("Reason (optional)")).toBeVisible();
  await expect(page.getByLabel(/Apply it now/)).toHaveCount(0);
  await page.getByRole("button", { name: "Save rule" }).click();
  await expect(page).toHaveURL("/rules");
  await expect(rowFor(page, name)).not.toContainText("Change waits");

  await rowFor(page, name).getByRole("switch").click();
  await page.getByRole("alertdialog").getByLabel("Reason").fill("Ready");
  await confirm(page, "Ask for approval");
  await open(page, name);
  await expect(waiting(page)).toBeVisible();
  await page.getByLabel("Value").fill("6144");
  await expect(page.getByText("It ends if you save this one.")).toBeVisible();
  await page.getByRole("button", { name: "Save rule" }).click();
  await expect(page).toHaveURL("/rules");
  await expect(rowFor(page, name)).toContainText("exactly ₹6,144");
  await expect(rowFor(page, name)).not.toContainText("Change waits");
});

test("an analyst can read a waiting change, also on a phone", async ({
  page,
  other,
}) => {
  const name = `Read only ${newCustomer()}`;
  await fillIn(other, name, 6_157);
  await other.getByLabel("Reason").fill("Please have a look");
  await other.getByRole("button", { name: "Ask for approval" }).click();
  await expect(other).toHaveURL("/rules");

  await page.setViewportSize({ width: 390, height: 844 });
  await signInAs(page, "analyst");
  await page.goto("/rules");
  await expect(rowFor(page, name)).toContainText("Change waits");
  await open(page, name);
  await expect(waiting(page)).toContainText("Please have a look");
  await expect(effect(page)).toContainText("Would match");
  await expect(waiting(page).getByRole("button")).toHaveCount(0);
  await expect(page.getByLabel("Reason")).toHaveCount(0);
  const width = await page.evaluate(() => document.body.scrollWidth);
  expect(width).toBeLessThanOrEqual(390);
});

test("it warns when nobody can approve, or one person might", async ({
  page,
  other,
}) => {
  const name = `Warnings ${newCustomer()}`;
  await signInAs(page, "admin");
  await page.route("**/api/rule-fields", async (route) => {
    const options = await (await route.fetch()).json();
    await route.fulfill({ json: { ...options, other_admins: 0 } });
  });
  await fillIn(page, name, 6_163);
  await expect(page.getByText("You're the only admin")).toBeVisible();
  await page.getByLabel("Reason").fill("Alone");
  await page.getByRole("button", { name: "Ask for approval" }).click();
  await expect(page).toHaveURL("/rules");

  await other.route(CHANGES, async (route) => {
    const changes = await (await route.fetch()).json();
    await route.fulfill({
      json: changes.map((change: object) => ({
        ...change,
        maybe_one_person: true,
      })),
    });
  });
  await open(other, name);
  await expect(waiting(other)).toContainText(
    "If you approve this, the history will say that one person may have used both accounts.",
  );
  await page.route("**/api/rules/*/versions", async (route) => {
    const [first] = await (await route.fetch()).json();
    const approval = {
      by: E2E_APPROVER.email,
      at: first.created_at,
      applied_first: false,
      maybe_one_person: true,
    };
    await route.fulfill({ json: [{ ...first, approval }] });
  });
  await open(page, name);
  await expect(version(page, 1)).toContainText("Approved by e2e-approver");
  await expect(version(page, 1)).toContainText(
    "One person may have used both accounts.",
  );
});

test("the menu counts the changes that this admin can decide on", async ({
  page,
}) => {
  await page.clock.install();
  await signInAs(page, "admin");
  // Made up, because other tests ask for changes at the same time.
  let changes = [{ mine: true }, { mine: false }, { mine: false }];
  let asked = 0;
  await page.route("**/api/rule-changes", (route) => {
    asked += 1;
    return route.fulfill({ json: changes });
  });
  await page.goto("/cases");
  await expect(menu(page)).toHaveText("Rules2 waiting for your decision");

  // It keeps looking, on any page.
  changes = [{ mine: true }];
  await page.clock.runFor("01:01");
  await expect(menu(page)).toHaveText("Rules");
  expect(asked).toBe(2);
});

test("an analyst has nothing to decide", async ({ page }) => {
  await signInAs(page, "analyst");
  const asked: string[] = [];
  page.on("request", (request) => asked.push(request.url()));
  await page.goto("/cases");
  await page.waitForLoadState("networkidle");
  await expect(menu(page)).toHaveText("Rules");
  expect(asked.filter((url) => url.endsWith("/rule-changes"))).toEqual([]);
});

test("the rules can be used when the changes can't be loaded", async ({
  page,
}) => {
  await signInAs(page, "admin");
  const fail = { status: 503, json: { detail: "Too slow." } };
  await page.route("**/api/rule-changes", (route) => route.fulfill(fail));
  await page.route(CHANGES, (route) => route.fulfill(fail));
  await page.goto("/rules");
  const problem = page.getByText(
    "Couldn't load which changes wait for approval. Too slow.",
  );
  await expect(problem).toBeVisible();
  await page.getByRole("link", { name: "High amount" }).click();
  await expect(page.getByLabel("Value")).toHaveValue("50000");
  await expect(problem).toBeVisible();

  await page.unroute(CHANGES);
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(problem).toHaveCount(0);
});
