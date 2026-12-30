import { expect, test } from "@playwright/test";

import { newCustomer, sendPayment, signInAs } from "./helpers";

test("the audit log shows who marked and cleared an account", async ({
  page,
  request,
}) => {
  const account = newCustomer();
  await sendPayment(request, account, 100);
  await signInAs(page, "admin");
  for (const verdict of ["mule", "cleared"]) {
    const response = await page.request.post(
      `/api/accounts/${account}/review`,
      { data: { verdict, note: "Checked" } },
    );
    expect(response.status()).toBe(201);
  }

  await page.getByRole("link", { name: "Audit log" }).click();
  await page.getByLabel("Show").selectOption("Account reviews");
  await expect(
    page.getByText(`Marked account ${account} as a mule`),
  ).toBeVisible();
  await expect(page.getByText(`Cleared account ${account}`)).toBeVisible();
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
