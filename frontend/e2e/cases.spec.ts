import {
  type APIRequestContext,
  type Browser,
  expect,
  type Page,
  test,
} from "@playwright/test";

import {
  dialogSaved,
  newCustomer,
  rowFor,
  sendPayment,
  signInAs,
} from "./helpers";
import { E2E_USERS } from "./users";

const ANALYST = E2E_USERS.analyst.email;
const ADMIN = E2E_USERS.admin.email;

const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });

/** The analyst, looking at the case of a payment that was just held. */
async function openCase(page: Page, request: APIRequestContext) {
  const customer = newCustomer();
  const { decision_id } = await sendPayment(request, customer, 25_000);
  await signInAs(page, "analyst");
  await page.goto(`/transactions/${decision_id}`);
  await page.getByRole("link", { name: "Go to case" }).click();
  await expect(page.getByText("Nobody has taken this case.")).toBeVisible();
  return customer;
}

/** The admin, looking at the same page in a browser of their own. */
async function openToo(browser: Browser, page: Page) {
  const other = await browser.newPage();
  await signInAs(other, "admin");
  await other.goto(page.url());
  return other;
}

test("a case is taken, taken over and decided by two people", async ({
  page,
  request,
  browser,
}) => {
  const customer = await openCase(page, request);
  const other = await openToo(browser, page);
  await expect(button(other, "Approve")).toBeEnabled();

  await button(page, "Take this case").click();
  await expect(
    page.getByText(/You have this case until \d+:\d+/),
  ).toBeVisible();
  await expect(button(page, "Approve")).toBeEnabled();

  // The other person sees it without a reload. They can still write a note.
  await expect(other.getByText(`${ANALYST} has this case until`)).toBeVisible({
    timeout: 10_000,
  });
  for (const name of ["Approve", "Reject"]) {
    await expect(button(other, name)).toBeDisabled();
    await expect(button(other, name)).toHaveAccessibleDescription(
      /take it over first/,
    );
  }
  await other.getByLabel("Add a note").fill("I know this customer.");
  await button(other, "Add note").click();
  await expect(other.getByText("I know this customer.")).toBeVisible();

  // Cancel changes nothing.
  await button(other, "Take over").click();
  await expect(
    other.getByText(`Take over this case from ${ANALYST}?`),
  ).toBeVisible();
  await button(other, "Cancel").click();
  await expect(other.getByText(`${ANALYST} has this case`)).toBeVisible();

  await button(other, "Take over").click();
  await button(other, "Take over case").click();
  await dialogSaved(other);
  await expect(other.getByText("You have this case until")).toBeVisible();
  await expect(page.getByText(`${ADMIN} has this case until`)).toBeVisible({
    timeout: 10_000,
  });
  await expect(button(page, "Reject")).toBeDisabled();

  await button(other, "Approve").click();
  await button(other, "Approve payment").click();
  await expect(other.getByText(/Approved by e2e-admin/)).toBeVisible();
  await expect(other.getByText("has this case")).toHaveCount(0);
  await expect(other.getByText("You have this case")).toHaveCount(0);

  // More than fit on a page, because other tests add entries at the same time.
  await other.route("**/api/audit-log?*", (route) =>
    route.continue({ url: `${route.request().url()}&page_size=100` }),
  );
  await other.goto("/audit?category=case");
  for (const text of [
    `Took a case: ₹25,000 from ${customer}`,
    `Took over a case from ${ANALYST}: ₹25,000 from ${customer}`,
  ]) {
    await expect(other.getByRole("link", { name: text })).toBeVisible();
  }
  await other.close();
});

test("the list shows who has a case, and finds yours", async ({
  page,
  request,
}) => {
  const customer = await openCase(page, request);
  await button(page, "Take this case").click();
  await expect(page.getByText("You have this case")).toBeVisible();

  await page.getByRole("link", { name: "Cases", exact: true }).first().click();
  await page.getByLabel("Show").selectOption("Mine");
  await expect(page).toHaveURL("/cases?taken=me");
  const you = rowFor(page, customer).getByRole("cell", {
    name: "You",
    exact: true,
  });
  await expect(you).toBeVisible();
  await page.getByLabel("Show").selectOption("Not taken");
  await expect(page).toHaveURL("/cases?taken=nobody");
  await expect(rowFor(page, customer)).toHaveCount(0);

  // Only open cases are taken, so the filter goes away for others.
  await page.getByLabel("Status").selectOption("All cases");
  await expect(page).toHaveURL("/cases?status=all");
  await expect(page.getByLabel("Show")).toHaveCount(0);
  await expect(you).toBeVisible();

  // A phone has no room for the column.
  const below = rowFor(page, customer).getByText("Taken by you");
  await expect(below).toBeHidden();
  await page.setViewportSize({ width: 375, height: 760 });
  await expect(below).toBeInViewport();
  await expect(you).toBeHidden();
  await page.setViewportSize({ width: 1280, height: 720 });

  await page.goto("/cases?taken=me");
  await rowFor(page, customer).getByRole("link").click();
  await button(page, "Give back").click();
  await expect(page.getByText("Nobody has taken this case.")).toBeVisible();
  await page.goBack();
  await expect(rowFor(page, customer)).toHaveCount(0);

  await page.goForward();
  await button(page, "Reject").click();
  await button(page, "Reject payment").click();
  await dialogSaved(page);
  await page.goto("/cases?status=rejected");
  await expect(rowFor(page, customer)).toBeVisible();
  await expect(
    page.getByRole("columnheader", { name: "Taken by" }),
  ).toHaveCount(0);
});

test("someone who is a moment late is told who was first", async ({
  page,
  request,
  browser,
}) => {
  await openCase(page, request);
  const other = await openToo(browser, page);

  // The first page keeps showing what it knew, until it tries to take the case.
  const url = `**/api/cases/${page.url().split("/").at(-1)}`;
  const known = await page.request.get(url.replace("**", ""));
  const stale = await known.json();
  let tried = false;
  page.on("request", (sent) => {
    if (sent.url().endsWith("/take")) tried = true;
  });
  await page.route(url, (route) =>
    tried ? route.continue() : route.fulfill({ json: stale }),
  );

  await button(other, "Take this case").click();
  await expect(other.getByText("You have this case")).toBeVisible();
  await button(page, "Take this case").click();
  await expect(page.getByText(`${ADMIN} has this case until`)).toBeVisible();
  await expect(button(page, "Take over")).toBeVisible();
  await expect(button(page, "Approve")).toBeDisabled();
  // Said once, not again as an error.
  await expect(page.getByText(`${ADMIN} has taken this case`)).toHaveCount(0);
  await other.close();
});

test("a double click takes a case only once", async ({ page, request }) => {
  await openCase(page, request);
  const sent: string[] = [];
  page.on("request", (each) => {
    if (each.method() === "POST") sent.push(each.url().split("/").at(-1)!);
  });
  // Slow enough for the first click to be finished.
  await button(page, "Take this case").dblclick({ delay: 150 });
  await expect(page.getByText("You have this case")).toBeVisible();
  await expect(button(page, "Give back")).toBeEnabled();
  expect(sent).toEqual(["take"]);

  // With the keyboard too, which stays on the button when its text changes.
  await button(page, "Give back").press("Enter");
  await expect(page.getByText("Nobody has taken this case.")).toBeVisible();
  await expect(button(page, "Take this case")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByText("You have this case")).toBeVisible();
});

test("a case that can't be taken now explains why", async ({
  page,
  request,
}) => {
  await openCase(page, request);
  await page.route("**/api/cases/*/take", (route) =>
    route.fulfill({ status: 500, body: "Internal Server Error" }),
  );
  await button(page, "Take this case").click();
  await expect(page.getByText("RiskShield isn't responding.")).toBeVisible();
  await page.unrouteAll();
  await button(page, "Take this case").click();
  await expect(page.getByText("You have this case")).toBeVisible();
  await expect(page.getByText("RiskShield isn't responding.")).toBeHidden();
});
