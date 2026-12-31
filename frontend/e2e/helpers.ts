import { randomUUID } from "node:crypto";

import {
  type APIRequestContext,
  expect,
  type Locator,
  type Page,
} from "@playwright/test";

import { E2E_API_KEY, E2E_API_URL, E2E_USERS } from "./users";

export async function signIn(
  page: Page,
  email: string,
  password: string,
): Promise<void> {
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

export async function signInAs(
  page: Page,
  role: keyof typeof E2E_USERS,
): Promise<void> {
  await page.goto("/login");
  await signIn(page, E2E_USERS[role].email, E2E_USERS[role].password);
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
}

export const newCustomer = () => `cust_${randomUUID().slice(0, 13)}`;

/** Send a real payment to the real API, as a payment system would. */
export async function sendPayment(
  request: APIRequestContext,
  customer: string,
  rupees: number,
  payee = "payee_7",
  device = `dev_${customer}`,
): Promise<{ decision_id: string; outcome: string }> {
  const response = await request.post(`${E2E_API_URL}/v1/decisions`, {
    headers: { "X-API-Key": E2E_API_KEY, "Idempotency-Key": randomUUID() },
    data: {
      type: "payment",
      customer_id: customer,
      device_id: device,
      amount_paise: rupees * 100,
      payee_id: payee,
      occurred_at: new Date().toISOString(),
    },
  });
  expect(response.status()).toBe(200);
  return response.json();
}

/** Say how an extra check ended, as a payment system would. Returns whether to go ahead. */
export async function endCheck(
  request: APIRequestContext,
  decision_id: string,
  result: "passed" | "failed" | "no_answer",
): Promise<boolean> {
  const response = await request.post(`${E2E_API_URL}/v1/check-results`, {
    headers: { "X-API-Key": E2E_API_KEY },
    data: { decision_id, result },
  });
  expect(response.status()).toBe(200);
  return (await response.json()).go_ahead;
}

/** Ask what staff decided about a held payment, as a payment system would. */
export async function askStaff(
  request: APIRequestContext,
  decision_id: string,
): Promise<[status: string, go_ahead: boolean]> {
  const response = await request.post(`${E2E_API_URL}/v1/staff-decisions`, {
    headers: { "X-API-Key": E2E_API_KEY },
    data: { decision_id },
  });
  expect(response.status()).toBe(200);
  const { status, go_ahead } = await response.json();
  return [status, go_ahead];
}

/** Let the time to decide on a held payment run out. Only the server for these tests can do it. */
export async function expireCase(
  request: APIRequestContext,
  decision_id: string,
): Promise<void> {
  const response = await request.post(
    `${E2E_API_URL}/e2e/expire/${decision_id}`,
  );
  expect(response.status()).toBe(204);
}

/** Say how a payment turned out, as a payment system would. */
export async function reportPayment(
  request: APIRequestContext,
  decision_id: string,
  verdict: "fraud" | "genuine",
): Promise<void> {
  const response = await request.post(`${E2E_API_URL}/v1/reports`, {
    headers: { "X-API-Key": E2E_API_KEY },
    data: { decision_id, verdict },
  });
  expect(response.status()).toBe(200);
}

/** Stop all of a customer's payments, as their app would. */
export async function stopPayments(
  request: APIRequestContext,
  customer_id: string,
): Promise<void> {
  const response = await request.post(`${E2E_API_URL}/v1/payment-stops`, {
    headers: { "X-API-Key": E2E_API_KEY },
    data: { customer_id },
  });
  expect(response.status()).toBe(200);
}

export const rowFor = (page: Page, text: string): Locator =>
  page.getByRole("row").filter({ hasText: text });

/**
 * Wait until a dialog has saved and closed. The note's text alone doesn't show that, because it is
 * in the open dialog's text box too.
 */
export async function dialogSaved(page: Page) {
  await expect(page.getByRole("alertdialog")).toHaveCount(0);
}
