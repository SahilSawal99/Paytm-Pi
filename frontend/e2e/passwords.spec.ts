import { expect, type Page, test } from "@playwright/test";

import { signIn, signInAs } from "./helpers";
import { E2E_CHANGER, E2E_NEWCOMER } from "./users";

const NEW_PASSWORD = "four random words here";

async function fillIn(
  page: Page,
  current: string,
  chosen: string,
  repeated = chosen,
): Promise<void> {
  await page.getByLabel(/^(Current|Temporary) password$/).fill(current);
  await page.getByLabel("New password", { exact: true }).fill(chosen);
  await page.getByLabel("New password again").fill(repeated);
  await page.getByRole("button", { name: "Change password" }).click();
}

test("someone with a temporary password has to choose their own first", async ({
  page,
}) => {
  const { email, password } = E2E_NEWCOMER;
  await page.goto("/login");
  await signIn(page, email, password);
  await expect(
    page.getByRole("heading", { name: "Choose your password" }),
  ).toBeVisible();
  for (const path of ["/", "/cases", "/settings", "/login"]) {
    await page.goto(path);
    await expect(page).toHaveURL("/new-password");
  }

  await page.getByRole("button", { name: "Change password" }).click();
  await expect(page.getByText("Enter your temporary password.")).toBeVisible();
  await expect(page.getByText("Use at least 12 characters.")).toBeVisible();
  await fillIn(page, password, NEW_PASSWORD, "something else entirely");
  await expect(
    page.getByText("The two passwords aren't the same."),
  ).toBeVisible();
  await fillIn(page, password, password);
  await expect(page.getByText("differs from your current one")).toBeVisible();
  await fillIn(page, password, email);
  await expect(
    page.getByText("Your password can't be your email."),
  ).toBeVisible();
  await fillIn(page, "not the temporary one", NEW_PASSWORD);
  await expect(
    page.getByText("Your current password is incorrect."),
  ).toBeVisible();

  await fillIn(page, password, NEW_PASSWORD);
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  // There is nothing left to choose.
  await page.goto("/new-password");
  await expect(page).toHaveURL("/");

  await page.getByRole("button", { name: "Sign out" }).click();
  await signIn(page, email, password);
  await expect(
    page.getByText("The email or password is incorrect."),
  ).toBeVisible();
  await signIn(page, email, NEW_PASSWORD);
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
});

test("changing your password signs you out on other devices only", async ({
  page,
  browser,
}) => {
  const { email, password } = E2E_CHANGER;
  const other = await (await browser.newContext()).newPage();
  for (const device of [other, page]) {
    await device.goto("/login");
    await signIn(device, email, password);
    await expect(
      device.getByRole("heading", { name: "Overview" }),
    ).toBeVisible();
  }

  await page.getByRole("link", { name: "Settings" }).click();
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
  const success = page.getByText("Your password was changed");
  await fillIn(page, "not my password", NEW_PASSWORD);
  await expect(
    page.getByText("Your current password is incorrect."),
  ).toBeVisible();
  await expect(success).toBeHidden();
  await fillIn(page, password, NEW_PASSWORD);
  await expect(success).toBeVisible();
  await expect(page.getByText("is incorrect")).toBeHidden();
  await expect(page.getByLabel("Current password")).toHaveValue("");

  await page.goto("/cases");
  await expect(page.getByRole("heading", { name: "Cases" })).toBeVisible();
  await other.goto("/cases");
  await expect(other).toHaveURL("/login");
  // The old message is gone as soon as they try again.
  await page.goto("/settings");
  await fillIn(page, "wrong once more", password);
  await expect(
    page.getByText("Your current password is incorrect."),
  ).toBeVisible();
  await other.context().close();

  await signOutAndCheckTheLog(page, email);
});

async function signOutAndCheckTheLog(page: Page, email: string): Promise<void> {
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL("/login");
  await signInAs(page, "admin");
  await page.goto("/audit?category=password");
  const theirs = page.getByRole("row").filter({ hasText: email });
  await expect(
    theirs.filter({ hasText: "Changed their password" }),
  ).toHaveCount(1);
  await expect(
    theirs.filter({ hasText: "Gave a wrong current password" }),
  ).toHaveCount(2);
}
