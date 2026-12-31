import {
  type APIRequestContext,
  type Browser,
  expect,
  type Locator,
  type Page,
  test,
} from "@playwright/test";

import {
  askStaff,
  dialogSaved,
  newCustomer,
  rowFor,
  sendPayment,
  signInAs,
} from "./helpers";
import { E2E_USERS } from "./users";

const ANALYST = E2E_USERS.analyst.email;

const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });

const card = (page: Page) =>
  page
    .locator("[data-slot=card]")
    .filter({ hasText: "This customer's held and blocked payments" });

const tick = (page: Page, amount: string): Locator =>
  card(page).getByLabel(`Choose the payment of ${amount} on`);

/** Not by its role, because it has none while a dialog covers the page. */
const line = (page: Page, amount: string): Locator =>
  card(page).locator("tr").filter({ hasText: amount });

/** Payments of one customer that were all held, in the order given. */
async function hold(
  request: APIRequestContext,
  customer: string,
  ...amounts: number[]
) {
  const ids: string[] = [];
  for (const rupees of amounts) {
    const payment = await sendPayment(request, customer, rupees);
    expect(payment.outcome).toBe("hold");
    ids.push(payment.decision_id);
  }
  return ids;
}

async function openCase(page: Page, decision_id: string) {
  await page.goto(`/transactions/${decision_id}`);
  await page.getByRole("link", { name: "Go to case" }).click();
  await page.waitForURL("**/cases/*");
  await expect(page.getByLabel("Add a note")).toBeVisible();
}

/** The admin, looking at the same page in a browser of their own. */
async function openToo(browser: Browser, page: Page) {
  const other = await browser.newPage();
  await signInAs(other, "admin");
  await other.goto(page.url());
  await expect(card(other)).toBeVisible();
  return other;
}

test("a customer's payments are one line, and several are rejected at once", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  const [first, second, third] = await hold(
    request,
    customer,
    25_000,
    30_000,
    21_000,
  );
  await signInAs(page, "analyst");
  await page.goto("/cases");
  const listed = rowFor(page, customer);
  await expect(listed).toHaveCount(1);
  await expect(listed).toContainText("23 hours left");
  await expect(listed).toContainText("Hold × 3");
  await expect(listed).toContainText("₹76,000");
  // It opens the one with the shortest time left.
  await listed.getByRole("link").click();
  await expect(
    page.getByRole("heading", { name: "Payment of ₹25,000" }),
  ).toBeVisible();
  await expect(line(page, "₹25,000")).toContainText("This payment");

  const all = card(page).getByLabel("Choose all open payments");
  await expect(button(page, "Reject payments")).toBeDisabled();
  await tick(page, "₹25,000").check();
  await expect(button(page, "Reject 1 payment")).toBeEnabled();
  await expect(all).toBeChecked({ indeterminate: true });
  await all.check();
  await expect(button(page, "Reject 3 payments")).toBeEnabled();
  await expect(all).toBeChecked();
  await tick(page, "₹21,000").uncheck();
  await expect(all).toBeChecked({ indeterminate: true });

  await button(page, "Reject 2 payments").click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toContainText("Reject 2 payments of ₹55,000 in total?");
  await expect(dialog).toContainText(
    "This records them as fraud and closes their cases. The payment system is told not to send the money. You can't undo it.",
  );
  await button(page, "Cancel").click();
  await dialogSaved(page);
  await expect(line(page, "₹30,000")).toContainText("Open");
  await button(page, "Reject 2 payments").click();
  await dialog.getByRole("button", { name: "Reject 2 payments" }).click();
  await dialogSaved(page);

  await expect(card(page).getByRole("status")).toHaveText(
    "2 payments rejected.",
  );
  for (const amount of ["₹25,000", "₹30,000"]) {
    await expect(line(page, amount)).toContainText("Rejectedby e2e-analyst");
    await expect(tick(page, amount)).toHaveCount(0);
  }
  await expect(page.getByText(/^Rejected by e2e-analyst@/)).toBeVisible();
  await expect(line(page, "₹21,000")).toContainText("Open");
  await expect(tick(page, "₹21,000")).not.toBeChecked();
  await expect(button(page, "Reject payments")).toBeDisabled();
  for (const decision_id of [first, second])
    expect(await askStaff(request, decision_id)).toEqual(["rejected", false]);
  expect(await askStaff(request, third)).toEqual(["waiting", false]);

  // The last one can still go ahead, from its own page.
  await card(page).getByRole("link", { name: "₹21,000" }).click();
  await expect(
    page.getByRole("heading", { name: "Payment of ₹21,000" }),
  ).toBeVisible();
  await expect(card(page)).toContainText("None of the others is waiting");
  await expect(card(page).getByRole("checkbox")).toHaveCount(0);
  await expect(card(page)).not.toContainText("most urgent");
  await button(page, "Approve").click();
  await button(page, "Approve payment").click();
  await dialogSaved(page);
  expect(await askStaff(request, third)).toEqual(["approved", true]);

  // Closed cases have a line each.
  await page.goto("/cases?status=rejected");
  await expect(rowFor(page, customer)).toHaveCount(2);
});

test("a payment that comes in meanwhile isn't rejected unseen", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  const [first] = await hold(request, customer, 25_000, 30_000);
  await signInAs(page, "analyst");
  await openCase(page, first);
  await card(page).getByLabel("Choose all open payments").check();
  await button(page, "Reject 2 payments").click();
  const [late] = await hold(request, customer, 22_000);
  // It's on the page by now, behind the dialog.
  await expect(line(page, "₹22,000")).toHaveCount(1, { timeout: 10_000 });
  const dialog = page.getByRole("alertdialog");
  await dialog.getByRole("button", { name: "Reject 2 payments" }).click();
  await dialogSaved(page);
  await expect(line(page, "₹30,000")).toContainText("Rejected");
  await expect(line(page, "₹22,000")).toContainText("Open");
  await expect(tick(page, "₹22,000")).not.toBeChecked();
  expect(await askStaff(request, late)).toEqual(["waiting", false]);
});

test("one that a colleague has just decided is left out", async ({
  page,
  request,
  browser,
}) => {
  const customer = newCustomer();
  const ids = await hold(request, customer, 25_000, 30_000, 21_000);
  await signInAs(page, "analyst");
  await openCase(page, ids[0]);
  await card(page).getByLabel("Choose all open payments").check();
  await button(page, "Reject 3 payments").click();

  const other = await openToo(browser, page);
  await card(other).getByRole("link", { name: "₹30,000" }).click();
  await expect(
    other.getByRole("heading", { name: "Payment of ₹30,000" }),
  ).toBeVisible();
  await button(other, "Approve").click();
  await button(other, "Approve payment").click();
  await dialogSaved(other);
  // The page behind the dialog knows, but the dialog still asks what it asked.
  await expect(line(page, "₹30,000")).toContainText("Approved", {
    timeout: 10_000,
  });
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toContainText("Reject 3 payments of ₹76,000 in total?");
  await dialog.getByRole("button", { name: "Reject 3 payments" }).click();
  await dialogSaved(page);

  const said = card(page).getByRole("status");
  await expect(said).toContainText(
    "2 payments rejected. 1 left out, because someone had just decided",
  );
  await expect(said).toContainText("₹30,000: approved by e2e-admin");
  expect(await askStaff(request, ids[1])).toEqual(["approved", true]);
  expect(await askStaff(request, ids[2])).toEqual(["rejected", false]);
  await other.close();
});

test("taking one takes them all, and others can't reject any", async ({
  page,
  request,
  browser,
}) => {
  const customer = newCustomer();
  const [first, second] = await hold(request, customer, 25_000, 30_000);
  await signInAs(page, "analyst");
  await openCase(page, first);
  await expect(
    page.getByText("Nobody has taken this customer's 2 open cases."),
  ).toBeVisible();
  const other = await openToo(browser, page);
  await tick(other, "₹30,000").check();

  await button(page, "Take all cases").click();
  await expect(
    page.getByText(
      /You have this customer's 2 open cases until \d+:\d+.*, and any new ones/,
    ),
  ).toBeVisible();
  const notice = `${ANALYST} has this customer's 2 open cases until`;
  await expect(other.getByText(notice)).toBeVisible({ timeout: 10_000 });
  for (const box of await card(other).getByRole("checkbox").all())
    await expect(box).toBeDisabled();
  await expect(button(other, "Reject 1 payment")).toBeDisabled();
  await expect(button(other, "Reject 1 payment")).toHaveAccessibleDescription(
    /take them over first/,
  );

  // The new one is theirs too.
  await hold(request, customer, 22_000);
  await expect(
    page.getByText("You have this customer's 3 open cases"),
  ).toBeVisible({ timeout: 10_000 });
  await page.goto("/cases?taken=me");
  await expect(rowFor(page, customer)).toContainText("Hold × 3");

  // From a case that is closed, the page says who has the others.
  await openCase(page, second);
  await button(page, "Reject").click();
  await button(page, "Reject payment").click();
  await dialogSaved(page);
  await other.goto(page.url());
  await expect(
    other.getByText(`${ANALYST} has the open ones. To reject any`),
  ).toBeVisible();
  await expect(button(other, "Reject payments")).toHaveAccessibleDescription(
    /take them over first/,
  );

  await card(other).getByRole("link", { name: "₹22,000" }).click();
  await button(other, "Take over").click();
  await expect(other.getByRole("alertdialog")).toContainText(
    `Take over this customer's 2 open cases from ${ANALYST}?`,
  );
  await button(other, "Take over cases").click();
  await dialogSaved(other);
  await tick(other, "₹25,000").check();
  await button(other, "Give back").click();
  await expect(
    other.getByText("Nobody has taken this customer's 2 open cases."),
  ).toBeVisible();

  await other.route("**/api/audit-log?*", (route) =>
    route.continue({ url: `${route.request().url()}&page_size=100` }),
  );
  await other.goto("/audit?category=case");
  for (const text of [
    `Took 2 cases of ${customer}`,
    `Took over 2 cases of ${customer} from ${ANALYST}`,
    `Gave back 2 cases of ${customer}`,
  ]) {
    await expect(other.getByRole("link", { name: text })).toBeVisible();
  }
  await other.close();
});

test("someone who takes them first is named in the dialog", async ({
  page,
  request,
  browser,
}) => {
  const customer = newCustomer();
  const ids = await hold(request, customer, 25_000, 30_000);
  await signInAs(page, "analyst");
  await openCase(page, ids[0]);
  const url = `**/api/cases/${page.url().split("/").at(-1)}`;
  const known = await page.request.get(url.replace("**", ""));
  const stale = await known.json();
  // The page keeps showing what it knew.
  await page.route(url, (route) => route.fulfill({ json: stale }));
  await card(page).getByLabel("Choose all open payments").check();
  await button(page, "Reject 2 payments").click();

  const other = await openToo(browser, page);
  await button(other, "Take all cases").click();
  await expect(other.getByText("You have this customer's")).toBeVisible();
  const dialog = page.getByRole("alertdialog");
  await dialog.getByRole("button", { name: "Reject 2 payments" }).click();
  await expect(dialog).toContainText(
    `${E2E_USERS.admin.email} has taken this customer's cases.`,
  );
  for (const decision_id of ids)
    expect(await askStaff(request, decision_id)).toEqual(["waiting", false]);
  await other.close();
});

test("held and blocked payments are rejected together, also on a phone", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  const [held] = await hold(request, customer, 25_000);
  let last = await sendPayment(request, customer, 100);
  for (let sent = 1; last.outcome !== "block" && sent < 12; sent++)
    last = await sendPayment(request, customer, 100);
  expect(last.outcome).toBe("block");

  await signInAs(page, "analyst");
  await page.goto("/cases?outcome=block");
  await expect(rowFor(page, customer)).toContainText("Hold");
  await expect(rowFor(page, customer)).toContainText("Block");
  await page.setViewportSize({ width: 375, height: 760 });
  await openCase(page, held);
  const sideways = () =>
    page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    );
  expect(await sideways()).toBe(false);
  await tick(page, "₹100").check();
  await button(page, "Reject 1 payment").click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toContainText("Reject 1 payment of ₹100?");
  await expect(dialog).toContainText(
    "This records it as fraud and closes its case. It was blocked already, so nothing else changes.",
  );
  await button(page, "Cancel").click();
  await tick(page, "₹25,000").check();
  await button(page, "Reject 2 payments").click();
  await expect(dialog).toContainText(
    "The payment system is told not to send the money for the held ones. The others were blocked already.",
  );
  await dialog.getByRole("button", { name: "Reject 2 payments" }).click();
  await dialogSaved(page);
  await expect(card(page).getByRole("status")).toHaveText(
    "2 payments rejected.",
  );
  await page.goto("/cases?status=rejected&outcome=block");
  await expect(rowFor(page, customer)).toHaveCount(1);
});
