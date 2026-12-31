import { expect, type Page, test } from "@playwright/test";

import {
  dialogSaved,
  newCustomer,
  reportPayment,
  rowFor,
  sendPayment,
  signInAs,
} from "./helpers";

const usedBy = (page: Page, customer: string) =>
  page
    .getByRole("table")
    .filter({ hasText: "First used" })
    .getByRole("row")
    .filter({ hasText: customer });

const payments = (page: Page) =>
  page.getByRole("region", { name: "Payments from this device" });

test("staff follow a payment to a thief's device, mark it and clear it", async ({
  page,
  request,
}) => {
  const [victim, next, third] = [newCustomer(), newCustomer(), newCustomer()];
  const device = `dev_${newCustomer()}`;
  const pay = (customer: string, rupees: number) =>
    sendPayment(request, customer, rupees, "payee_7", device);
  const stolen = await pay(victim, 900);
  await reportPayment(request, stolen.decision_id, "fraud");
  const checked = await pay(next, 500);
  expect(checked.outcome).toBe("challenge");

  await signInAs(page, "analyst");
  await page.goto(`/transactions/${checked.decision_id}`);
  await expect(page.getByText("Recent fraud on this device")).toBeVisible();
  await page.getByRole("link", { name: "See this device" }).click();

  await expect(page.getByRole("heading", { name: device })).toBeVisible();
  await expect(page.getByText("None for more than 30 days")).toBeVisible();
  await expect(usedBy(page, victim).getByRole("cell").nth(2)).toHaveText("1");
  await expect(usedBy(page, next).getByRole("cell").nth(2)).toHaveText("0");
  await expect(payments(page).getByText("1–2 of 2")).toBeVisible();
  await payments(page).getByLabel("Verdict").selectOption("Fraud");
  await expect(payments(page).getByText("1–1 of 1")).toBeVisible();
  await payments(page).getByRole("link", { name: victim }).click();
  await expect(page).toHaveURL(`/transactions/${stolen.decision_id}`);

  // Marked as fraud, so this page asks who else may have been robbed.
  await page.getByRole("link", { name: "See who else used it" }).click();
  await expect(page.getByText("Nobody has reviewed this device")).toBeVisible();

  // A reason is required. Nobody has used it for long, so there is nothing to warn about.
  await page.getByRole("button", { name: "Mark as used for fraud" }).click();
  const confirm = page.getByRole("button", { name: "Mark device" });
  await expect(confirm).toBeDisabled();
  await expect(page.getByRole("alertdialog")).not.toContainText("30 days");
  await page.getByLabel("Why?").fill("Two strangers in ten minutes.");
  await confirm.click();
  await dialogSaved(page);
  await expect(
    page.getByRole("heading", { name: device }).getByText("Used for fraud"),
  ).toBeVisible();
  await expect(page.getByText("Two strangers in ten minutes.")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Mark as used for fraud" }),
  ).toBeHidden();
  const blocked = await pay(third, 1);
  expect(blocked.outcome).toBe("block");
  await page.goto(`/transactions/${blocked.decision_id}`);
  await page.getByRole("link", { name: "See this device" }).click();

  await page.getByRole("button", { name: "Clear", exact: true }).click();
  await page.getByLabel("Why?").fill("A shop's tablet.");
  await page.getByRole("button", { name: "Clear device" }).click();
  await expect(page.getByText(/^Cleared until/)).toBeVisible();
  expect((await pay(third, 1)).outcome).toBe("allow");
});

test("marking warns about a customer's own phone", async ({
  page,
  request,
}) => {
  await signInAs(page, "analyst");
  await page.goto("/devices/dev_0150"); // made-up history, used for 179 days
  await expect(page.getByText("1 for more than 30 days")).toBeVisible();
  await page.getByRole("button", { name: "Mark as used for fraud" }).click();
  // Read out with the question, not only shown.
  await expect(page.getByRole("alertdialog")).toHaveAccessibleDescription(
    /1 customer has used this device for more than 30 days.*blocks them too/,
  );
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByText("Nobody has reviewed this device")).toBeVisible();

  // Doing it anyway really does block them.
  await page.getByRole("button", { name: "Mark as used for fraud" }).click();
  await page.getByLabel("Why?").fill("They gave the phone away.");
  await page.getByRole("button", { name: "Mark device" }).click();
  await dialogSaved(page);
  const own = await sendPayment(
    request,
    "cust_0150",
    10,
    "payee_7",
    "dev_0150",
  );
  expect(own.outcome).toBe("block");
  await page.goto(`/transactions/${own.decision_id}`);
  await expect(page.getByText("Device used for fraud")).toBeVisible();
  await page.getByRole("link", { name: "See this device" }).click();
  await expect(page.getByText("They gave the phone away.")).toBeVisible();
});

test("a rejected case leads to the device", async ({ page, request }) => {
  const customer = newCustomer();
  const held = await sendPayment(request, customer, 25_000);
  expect(held.outcome).toBe("hold");
  await signInAs(page, "analyst");
  await page.goto(`/transactions/${held.decision_id}`);
  await page.getByRole("link", { name: "Go to case" }).click();
  await expect(page.getByText("Nobody has said yet.")).toBeVisible();
  const link = page.getByRole("link", { name: "See who else used it" });
  await expect(link).toHaveCount(0);

  await page.getByRole("button", { name: "Reject" }).click();
  await page.getByRole("button", { name: "Reject payment" }).click();
  await link.click();
  await expect(
    page.getByRole("heading", { name: `dev_${customer}` }),
  ).toBeVisible();
  // Rejecting says nothing about the device. It may be the customer's own.
  await expect(page.getByText("Nobody has reviewed this device")).toBeVisible();
});

test("devices can be found by state and by ID", async ({ page, request }) => {
  const customer = newCustomer();
  const device = `phone:${customer}@home`;
  const { decision_id } = await sendPayment(
    request,
    customer,
    100,
    "payee_7",
    device,
  );
  await signInAs(page, "admin");
  await page
    .getByRole("navigation", { name: "Main" })
    .getByRole("link", { name: "Devices" })
    .click();
  await expect(page.getByLabel("Show")).toHaveValue("suspect");

  // Nothing is wrong with it, but a search still finds it.
  await page.getByLabel("Device ID starts with").fill(device);
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page.getByLabel("Show")).toHaveValue("all");
  await expect(rowFor(page, device).getByRole("cell").nth(3)).toHaveText("0");
  await page.getByLabel("Show").selectOption("Recent fraud, not reviewed");
  await expect(page.getByText("No devices match these filters.")).toBeVisible();

  // The list updates by itself once there is fraud.
  await reportPayment(request, decision_id, "fraud");
  await expect(rowFor(page, device).getByRole("cell").nth(3)).toHaveText("1", {
    timeout: 10_000,
  });
  await rowFor(page, device).getByRole("link").click();
  await expect(page.getByRole("heading", { name: device })).toBeVisible();
  await page.getByRole("button", { name: "Mark as used for fraud" }).click();
  await page.getByLabel("Why?").fill("Reported by the bank");
  await page.getByRole("button", { name: "Mark device" }).click();
  await dialogSaved(page);
  await page.goto(`/devices?show=fraud&device=${encodeURIComponent(device)}`);
  await expect(rowFor(page, device)).toContainText("Used for fraud");
  await rowFor(page, device).getByRole("link").click();
  await page.getByRole("button", { name: "Clear", exact: true }).click();
  await page.getByLabel("Why?").fill("The bank was wrong");
  await page.getByRole("button", { name: "Clear device" }).click();
  await dialogSaved(page);

  await page.getByRole("link", { name: "Audit log" }).click();
  await page.getByLabel("Show").selectOption("Device actions");
  await expect(
    page.getByRole("link", { name: `Cleared device ${device}` }),
  ).toBeVisible();
  await page
    .getByRole("link", { name: `Marked device ${device} as used for fraud` })
    .click();
  await expect(page.getByRole("heading", { name: device })).toBeVisible();
});

test("an unknown device says so", async ({ page }) => {
  await signInAs(page, "analyst");
  await page.goto("/devices/dev_nobody");
  await expect(
    page.getByText("No event has come from this device."),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Clear" })).toHaveCount(0);
});
