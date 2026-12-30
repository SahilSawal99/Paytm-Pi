import { randomUUID } from "node:crypto";

import {
  type APIRequestContext,
  expect,
  type Page,
  test,
} from "@playwright/test";

import { dialogSaved, rowFor, signInAs } from "./helpers";
import { E2E_API_URL } from "./users";

const newName = () => `till ${randomUUID().slice(0, 13)}`;

/** What a till gets when it asks for a decision with this key. */
async function ask(request: APIRequestContext, key: string): Promise<number> {
  const response = await request.post(`${E2E_API_URL}/v1/decisions`, {
    headers: { "X-API-Key": key, "Idempotency-Key": randomUUID() },
    data: {
      type: "signup",
      customer_id: randomUUID(),
      device_id: randomUUID(),
      occurred_at: new Date().toISOString(),
    },
  });
  return response.status();
}

async function openKeys(page: Page): Promise<void> {
  await signInAs(page, "admin");
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "API keys" })).toBeVisible();
}

async function add(page: Page, name: string): Promise<void> {
  await page.getByRole("button", { name: "Add key" }).click();
  await page.getByLabel("Name").fill(name);
  await page.getByLabel("Name").press("Enter");
}

/** Click a button in the key's row, and the same one in the dialog that asks first. */
async function change(
  page: Page,
  name: string,
  what: string,
  oldKeyStops?: string,
): Promise<void> {
  await rowFor(page, name)
    .getByRole("button", { name: `${what}: ${name}` })
    .click();
  const confirm = page
    .getByRole("alertdialog")
    .getByRole("button", { name: what });
  if (oldKeyStops) {
    await expect(confirm).toBeDisabled();
    await page
      .getByLabel("When should the old key stop?")
      .selectOption(oldKeyStops);
  }
  await confirm.click();
}

/** Reads the key that is shown once, and closes it. */
async function takeKey(page: Page, name: string): Promise<string> {
  await expect(
    page.getByRole("alertdialog", { name: `New key for ${name}` }),
  ).toBeVisible();
  const key = await page.getByRole("textbox", { name: "API key" }).inputValue();
  expect(key).toMatch(/^rsk_[0-9a-f]{48}$/);
  await page.getByRole("button", { name: "Done" }).click();
  await dialogSaved(page);
  return key;
}

test("a key from its first day to its last, and back again", async ({
  page,
  request,
}) => {
  test.slow();
  const name = newName();
  await openKeys(page);
  await add(page, name);
  const first = await takeKey(page, name);
  const row = rowFor(page, name);
  await expect(row).toContainText("None in 30 days");
  expect(await ask(request, first)).toBe(200);
  await page.reload();
  await expect(row).toContainText("On");
  await expect(row).not.toContainText("None in 30 days");
  await expect(row).not.toContainText("Loading");

  await change(page, name, "Replace", "in_24_hours");
  await expect(page.getByText("The old key stops then.")).toBeVisible();
  const second = await takeKey(page, name);
  await expect(row).toContainText("Old key works until");
  expect(await ask(request, first)).toBe(200);
  expect(await ask(request, second)).toBe(200);

  await change(page, name, "Replace", "now");
  const third = await takeKey(page, name);
  await expect(row).not.toContainText("Old key works until");
  expect(await ask(request, first)).toBe(401);
  expect(await ask(request, second)).toBe(401);
  expect(await ask(request, third)).toBe(200);

  await change(page, name, "Switch off");
  await dialogSaved(page);
  await expect(row).toContainText("Switched off");
  expect(await ask(request, third)).toBe(401);
  await change(page, name, "Switch on");
  const fourth = await takeKey(page, name);
  await expect(row).toContainText("On");
  expect(await ask(request, third)).toBe(401);
  expect(await ask(request, fourth)).toBe(200);

  await page.goto("/audit?category=key");
  for (const text of [
    `Added API key “${name}”`,
    `Replaced API key “${name}”. The old one works until`,
    `Replaced API key “${name}”. The old one stopped at once`,
    `Switched off API key “${name}”`,
    `Switched on API key “${name}” again, with a new key`,
  ]) {
    await expect(page.getByText(text)).toBeVisible();
  }
});

test("a second admin is told that the key was just replaced", async ({
  page,
  browser,
}) => {
  const name = newName();
  await openKeys(page);
  await add(page, name);
  await takeKey(page, name);
  await add(page, name.toUpperCase());
  await expect(page.getByText("already has this name")).toBeVisible();
  await page.getByRole("button", { name: "Cancel" }).click();

  const context = await browser.newContext();
  const other = await context.newPage();
  await openKeys(other);
  await change(other, name, "Replace", "now");
  await takeKey(other, name);
  await context.close();

  await change(page, name, "Replace", "now");
  await expect(
    page.getByText("Someone else has just replaced this key."),
  ).toBeVisible();
  // Once they know, they still can.
  await page.getByRole("button", { name: "Cancel" }).click();
  await page.reload();
  await change(page, name, "Replace", "now");
  await takeKey(page, name);
});

test("a key can be switched off while the last events can't be found", async ({
  page,
}) => {
  const name = newName();
  await page.route("**/api/api-keys/last-events", (route) =>
    route.fulfill({ status: 503, json: { detail: "Too slow." } }),
  );
  await openKeys(page);
  await add(page, name);
  await takeKey(page, name);
  const row = rowFor(page, name);
  await expect(row).toContainText("Unknown");
  await change(page, name, "Switch off");
  await dialogSaved(page);
  await expect(row).toContainText("Switched off");
});

test("analysts don't see the keys, and a failed load is explained", async ({
  page,
}) => {
  await signInAs(page, "analyst");
  await page.goto("/settings");
  await expect(
    page.getByRole("heading", { name: "Your password" }),
  ).toBeVisible();
  await expect(page.getByRole("heading", { name: "API keys" })).toHaveCount(0);

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL("/login");
  await page.route("**/api/api-keys", (route) => route.abort());
  await openKeys(page);
  const keys = page.getByRole("region", { name: "API keys" });
  await expect(keys.getByText("isn't responding")).toBeVisible();
  await page.unroute("**/api/api-keys");
  await keys.getByRole("button", { name: "Try again" }).click();
  await expect(rowFor(page, "simulator")).toBeVisible();
});
