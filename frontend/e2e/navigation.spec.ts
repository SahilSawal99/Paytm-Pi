import { expect, type Page, test } from "@playwright/test";

import { newCustomer, sendPayment, signIn, signInAs } from "./helpers";
import { E2E_USERS } from "./users";

const PAGE_REQUESTS = /[?&]_rsc=/;

const menu = (page: Page, name: string) =>
  page
    .getByRole("navigation", { name: "Main" })
    // There may be a number after it, because other tests ask for changes to rules.
    .getByRole("link", { name: new RegExp(`^${name}`) });

/**
 * From here on, a page that isn't there yet can't be loaded. Next.js then loads the whole site again
 * instead, which the function that this returns notices.
 */
async function stopLoadingPages(page: Page): Promise<() => Promise<void>> {
  await page.route(PAGE_REQUESTS, (route) => route.abort());
  await page.evaluate(() => document.body.setAttribute("data-same", ""));
  return () => expect(page.locator("body[data-same]")).toBeAttached();
}

test("pages from the menu are loaded before they are chosen", async ({
  page,
}) => {
  await signInAs(page, "admin");
  await page.waitForLoadState("networkidle");
  const expectSameSite = await stopLoadingPages(page);
  for (const name of [
    "Transactions",
    "Cases",
    "Alerts",
    "Accounts",
    "Devices",
    "Rules",
    "Results",
    "Audit log",
    "Settings",
  ]) {
    await menu(page, name).click();
    await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
    await expectSameSite();
  }
});

test("a page from a list is loaded once someone points at it", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  await sendPayment(request, customer, 100);
  await signInAs(page, "analyst");
  await page.waitForLoadState("networkidle");

  const loaded: string[] = [];
  page.on("requestfinished", (request) => {
    if (PAGE_REQUESTS.test(request.url())) loaded.push(request.url());
  });
  await page.goto(`/transactions?customer=${customer}`);
  const link = page.getByRole("link", { name: customer });
  await expect(link).toBeVisible();
  await page.waitForLoadState("networkidle");
  const details = () => loaded.filter((url) => /transactions\/\w/.test(url));
  expect(details()).toEqual([]);

  await link.hover();
  await expect.poll(() => details().length).toBeGreaterThan(0);
  await page.waitForLoadState("networkidle");
  const expectSameSite = await stopLoadingPages(page);
  await link.click();
  await expect(
    page.getByRole("heading", { name: "Payment of ₹100" }),
  ).toBeVisible();
  await expectSameSite();
});

test("the next person to sign in sees none of the last one's pages", async ({
  page,
}) => {
  await signInAs(page, "admin");
  await menu(page, "Rules").click();
  await expect(page.getByRole("link", { name: "New rule" })).toBeVisible();
  await menu(page, "Settings").click();
  await expect(page.getByRole("heading", { name: "Staff" })).toBeVisible();

  // In the same tab, without loading the site again.
  await page.getByRole("button", { name: "Sign out" }).click();
  const { email, password } = E2E_USERS.analyst;
  await signIn(page, email, password);
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await expect(menu(page, "Audit log")).toBeHidden();

  await menu(page, "Rules").click();
  await expect(page.getByRole("heading", { name: "Rules" })).toBeVisible();
  await expect(page.getByRole("link", { name: "High amount" })).toBeVisible();
  await expect(page.getByRole("link", { name: "New rule" })).toBeHidden();
  await menu(page, "Settings").click();
  await expect(
    page.getByRole("heading", { name: "Your password" }),
  ).toBeVisible();
  await expect(page.getByRole("heading", { name: "Staff" })).toBeHidden();
});
