import { expect, test } from "@playwright/test";

import {
  dialogSaved,
  newCustomer,
  rowFor,
  sendPayment,
  signInAs,
} from "./helpers";

test("an analyst follows a held payment to its account and reviews it", async ({
  page,
  request,
}) => {
  const account = newCustomer();
  const senders = Array.from({ length: 5 }, newCustomer);
  for (const sender of senders) {
    await sendPayment(request, sender, 6_000, account);
  }
  await sendPayment(request, account, 15_000, "receiver_1");
  const held = await sendPayment(request, account, 10_000, "receiver_1");
  expect(held.outcome).toBe("hold");

  await signInAs(page, "analyst");
  await page.goto(`/transactions/${held.decision_id}`);
  await page.getByRole("link", { name: "Go to case" }).click();
  await expect(page.getByText("Money passed on quickly")).toBeVisible();
  await page.getByRole("link", { name: account, exact: true }).click();

  await expect(page.getByRole("heading", { name: account })).toBeVisible();
  await expect(page.getByText("₹30,000")).toBeVisible();
  await expect(page.getByText("From 5 people in 24 hours")).toBeVisible();
  await expect(page.getByText("50%")).toBeVisible(); // the held payment didn't go out
  const graph = page.getByRole("group", { name: /^Graph/ });
  await expect(graph.getByRole("link", { name: /payment/ })).toHaveCount(6);
  await expect(graph.getByRole("link", { name: "receiver_1" })).toBeVisible();
  await expect(page.getByRole("row", { name: /Paid in/ })).toHaveCount(5);
  await expect(page.getByRole("row", { name: /Paid out/ })).toContainText(
    "₹15,000",
  );
  await expect(page.getByText("Nobody has reviewed")).toBeVisible();

  // A reason is required.
  await page.getByRole("button", { name: "Mark as mule" }).click();
  const confirm = page.getByRole("button", { name: "Mark account" });
  await expect(confirm).toBeDisabled();
  await page.getByLabel("Why?").fill("Five strangers paid in.");
  await confirm.click();
  await dialogSaved(page);
  await expect(page.getByText("Five strangers paid in.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Mark as mule" })).toBeHidden();
  const blocked = await sendPayment(request, senders[0], 100, account);
  expect(blocked.outcome).toBe("block");

  // From a sender's page, the account now stands out as a mule.
  await graph.getByRole("link", { name: senders[0] }).click();
  await expect(page.getByRole("heading", { name: senders[0] })).toBeVisible();
  await expect(page.getByRole("row", { name: account })).toContainText(
    "Confirmed mule",
  );
  await page.goBack();

  await page.getByRole("button", { name: "Clear", exact: true }).click();
  await page.getByLabel("Why?").fill("Trip money, checked by phone.");
  await page.getByRole("button", { name: "Clear account" }).click();
  await expect(page.getByText(/^Cleared until/)).toBeVisible();
  const allowed = await sendPayment(request, account, 10_000, "receiver_1");
  expect(allowed.outcome).toBe("allow");
});

test("accounts can be found by state and by ID", async ({ page, request }) => {
  const account = `upi:${newCustomer()}@bank`;
  await sendPayment(request, account, 100);
  await signInAs(page, "admin");
  await page.getByRole("link", { name: "Accounts" }).click();
  await expect(rowFor(page, "payee_7")).toBeVisible();

  // It has only sent money, but a search still finds it.
  await expect(rowFor(page, account)).toHaveCount(0);
  await page.getByLabel("Account ID starts with").fill(account);
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page.getByLabel("Show")).toHaveValue("all");
  await rowFor(page, account).getByRole("link").click();
  await expect(page.getByRole("heading", { name: account })).toBeVisible();

  await page.getByRole("button", { name: "Mark as mule" }).click();
  await page.getByLabel("Why?").fill("Reported by the bank");
  await page.getByRole("button", { name: "Mark account" }).click();
  await dialogSaved(page);
  await expect(page.getByText("Reported by the bank")).toBeVisible();
  await page.goto("/accounts?show=mule");
  await expect(rowFor(page, account)).toContainText("Confirmed mule");

  await page.getByRole("link", { name: "Audit log" }).click();
  await page.getByLabel("Show").selectOption("Account actions");
  await page.getByRole("link", { name: `Marked account ${account}` }).click();
  await expect(page.getByRole("heading", { name: account })).toBeVisible();
});

test("on a phone, the table stands in for the graph", async ({
  page,
  request,
}) => {
  const account = newCustomer();
  const sender = newCustomer();
  await sendPayment(request, sender, 100, account);
  await signInAs(page, "analyst");
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto(`/accounts/${account}`);
  await expect(page.getByRole("row", { name: sender })).toBeVisible();
  await expect(page.getByRole("group", { name: /^Graph/ })).toHaveCount(0);

  await page.getByLabel("Time range").selectOption("7d");
  await expect(page.getByRole("row", { name: sender })).toBeVisible();
});

test("the starter mule rules are explained on the Rules page", async ({
  page,
}) => {
  await signInAs(page, "admin");
  await page.goto("/rules");
  const rule = page.getByRole("row", { name: /Money passed on quickly/ });
  await expect(rule).toContainText("Mule account");
  await expect(rule).toContainText("₹25,000");
  await expect(rule).toContainText("at least 80%");
  await expect(rule).toContainText("Customer cleared by staff: No");
  await expect(
    page.getByRole("row", { name: /Confirmed mule/ }),
  ).toContainText("Block");
});
