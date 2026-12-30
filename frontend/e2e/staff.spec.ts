import { randomUUID } from "node:crypto";

import { expect, type Locator, type Page, test } from "@playwright/test";

import { dialogSaved, rowFor, signIn, signInAs } from "./helpers";

const OWN_PASSWORD = "four random words here";
const newEmail = () => `${randomUUID().slice(0, 13)}@riskshield.example`;

async function openStaff(page: Page): Promise<void> {
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Staff" })).toBeVisible();
}

async function add(page: Page, email: string, role: string): Promise<void> {
  await page.getByRole("button", { name: "Add someone" }).click();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Role").selectOption(role);
  await page.getByRole("button", { name: "Add", exact: true }).click();
}

/** Click a button in someone's row, and the same one in the dialog that asks first. */
async function change(page: Page, email: string, what: string): Promise<void> {
  await rowFor(page, email)
    .getByRole("button", { name: `${what}: ${email}` })
    .click();
  await page
    .getByRole("alertdialog")
    .getByRole("button", { name: what })
    .click();
}

const secret = (page: Page): Locator =>
  page.getByRole("textbox", { name: "Temporary password" });

/** Reads the password that is shown once, and closes it. */
async function takePassword(page: Page, email: string): Promise<string> {
  await expect(
    page.getByRole("alertdialog", {
      name: `Temporary password for ${email}`,
    }),
  ).toBeVisible();
  const password = await secret(page).inputValue();
  expect(password).toMatch(/^[a-z2-9]{4}(-[a-z2-9]{4}){3}$/);
  await page.getByRole("button", { name: "Done" }).click();
  await dialogSaved(page);
  await expect(page.getByText(password)).toHaveCount(0);
  return password;
}

async function chooseOwn(page: Page, temporary: string): Promise<void> {
  await expect(page).toHaveURL("/new-password");
  await page.getByLabel("Temporary password").fill(temporary);
  await page.getByLabel("New password", { exact: true }).fill(OWN_PASSWORD);
  await page.getByLabel("New password again").fill(OWN_PASSWORD);
  await page.getByRole("button", { name: "Change password" }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
}

test("from a first day at work to the last, and back again", async ({
  page,
  browser,
}) => {
  test.slow();
  const email = newEmail();
  await signInAs(page, "admin");
  await openStaff(page);
  await add(page, email, "analyst");
  let password = await takePassword(page, email);
  const row = rowFor(page, email);
  await expect(row).toContainText("Analyst");
  await expect(row).toContainText("Temporary password until");

  const context = await browser.newContext();
  const theirs = await context.newPage();
  await theirs.goto("/login");
  await signIn(theirs, email, password);
  await chooseOwn(theirs, password);
  await theirs.goto("/settings");
  await expect(
    theirs.getByRole("heading", { name: "Your password" }),
  ).toBeVisible();
  await expect(theirs.getByRole("heading", { name: "Staff" })).toHaveCount(0);
  await openStaff(page);
  await expect(row).toContainText("Enabled");
  await expect(row).not.toContainText("Temporary password until");

  // More rights, without signing in again.
  await change(page, email, "Make admin");
  await dialogSaved(page);
  await expect(row).toContainText("Admin");
  await openStaff(theirs);
  const own = rowFor(theirs, email);
  await expect(own).toContainText("This is you");
  await expect(own.getByRole("button")).toHaveCount(0);
  await change(page, email, "Make analyst");
  await dialogSaved(page);
  await theirs.goto("/audit");
  await expect(theirs.getByText("Admins only")).toBeVisible();

  await change(page, email, "Reset password");
  password = await takePassword(page, email);
  await theirs.goto("/cases");
  await expect(theirs).toHaveURL("/login");
  await signIn(theirs, email, OWN_PASSWORD);
  await expect(
    theirs.getByText("The email or password is incorrect."),
  ).toBeVisible();
  await signIn(theirs, email, password);
  await expect(theirs).toHaveURL("/new-password");

  await change(page, email, "Disable");
  await dialogSaved(page);
  await expect(row).toContainText("Disabled");
  await theirs.goto("/");
  await expect(theirs).toHaveURL("/login");
  await signIn(theirs, email, password);
  await expect(
    theirs.getByText("The email or password is incorrect."),
  ).toBeVisible();

  await change(page, email, "Enable");
  password = await takePassword(page, email);
  await expect(row).toContainText("Enabled");
  await signIn(theirs, email, password);
  await chooseOwn(theirs, password);
  await context.close();

  await page.goto("/audit?category=staff");
  for (const text of [
    `Added ${email} to the staff, as an analyst`,
    `Changed ${email} from analyst to admin`,
    `Changed ${email} from admin to analyst`,
    `Disabled ${email}`,
    `Enabled ${email} as an analyst, with a temporary password`,
  ]) {
    await expect(page.getByText(text, { exact: true })).toBeVisible();
  }
});

test("the temporary password can be copied, and isn't lost by accident", async ({
  page,
  context,
}) => {
  await signInAs(page, "admin");
  await openStaff(page);
  await add(page, newEmail(), "analyst");
  const password = await secret(page).inputValue();
  await page.keyboard.press("Escape");
  await page.mouse.click(5, 5);
  await expect(secret(page)).toBeVisible();

  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.getByRole("button", { name: "Copy" }).click();
  await expect(page.getByRole("button", { name: "Copied" })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
    password,
  );

  await page.evaluate(() => {
    navigator.clipboard.writeText = () => Promise.reject(new Error("no"));
  });
  await page.getByRole("button", { name: "Copied" }).click();
  await expect(page.getByText("didn't allow copying")).toBeVisible();
});

test("what isn't possible is explained", async ({ page, browser }) => {
  const email = newEmail();
  await signInAs(page, "admin");
  await openStaff(page);

  await page.getByRole("button", { name: "Add someone" }).click();
  const save = page.getByRole("button", { name: "Add", exact: true });
  await expect(save).toBeDisabled();
  await page.getByLabel("Email").fill("someone");
  await save.click();
  await expect(page.getByText("Enter a full email")).toBeVisible();
  await page.getByLabel("Email").fill("someone@ex_ample.com");
  await save.click();
  await expect(page.getByText("details aren't valid")).toBeVisible();
  // Enter works as well as the button.
  await page.getByLabel("Email").fill(email.toUpperCase());
  await page.getByLabel("Email").press("Enter");
  await takePassword(page, email);
  await add(page, email, "admin");
  await expect(page.getByText("on the list already")).toBeVisible();
  await page.getByRole("button", { name: "Cancel" }).click();

  // Another admin is first, while this page still shows how it was.
  const context = await browser.newContext();
  const other = await context.newPage();
  await signInAs(other, "admin");
  await openStaff(other);
  await change(other, email, "Disable");
  await dialogSaved(other);
  await context.close();
  await change(page, email, "Reset password");
  await expect(page.getByText("This person is disabled.")).toBeVisible();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(rowFor(page, email)).toContainText("Disabled");
});

test("the rest of the page works when the staff can't be loaded", async ({
  page,
}) => {
  await signInAs(page, "admin");
  await page.route("**/api/staff", (route) => route.abort());
  await page.goto("/settings");
  await expect(page.getByText("isn't responding")).toBeVisible();
  await expect(page.getByLabel("Current password")).toBeVisible();
  await page.unroute("**/api/staff");
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("This is you")).toBeVisible();
});
