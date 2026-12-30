import { expect, type Page, test } from "@playwright/test";

import { E2E_USERS } from "./users";

async function signIn(page: Page, email: string, password: string) {
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

test("signed-out visitors are sent to the login page", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL("/login");
});

test("empty fields are explained", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("Enter your email.")).toBeVisible();
  await expect(page.getByText("Enter your password.")).toBeVisible();
});

for (const [role, user] of Object.entries(E2E_USERS)) {
  test(`${role} can sign in and out`, async ({ page, context }) => {
    await page.goto("/login");
    await signIn(page, user.email, "not the password");
    await expect(
      page.getByText("The email or password is incorrect."),
    ).toBeVisible();

    await signIn(page, user.email, user.password);
    await expect(page).toHaveURL("/");
    await expect(page.getByText(user.email)).toBeVisible();
    await expect(page.getByText(role, { exact: true })).toBeVisible();

    const [cookie] = await context.cookies();
    expect(cookie).toMatchObject({
      name: "riskshield_session",
      httpOnly: true,
      sameSite: "Lax",
    });

    await page.goto("/login");
    await expect(page).toHaveURL("/");

    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL("/login");
    await page.goto("/");
    await expect(page).toHaveURL("/login");
  });
}

test("login says so when the API can't be reached", async ({ page }) => {
  await page.route("**/api/auth/login", (route) => route.abort());
  await page.goto("/login");
  await signIn(page, "someone@example.com", "whatever");
  await expect(page.getByText("RiskShield isn't responding.")).toBeVisible();
});
