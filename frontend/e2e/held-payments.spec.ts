import {
  type APIRequestContext,
  expect,
  type Page,
  test,
} from "@playwright/test";

import {
  askStaff,
  dialogSaved,
  expireCase,
  newCustomer,
  rowFor,
  sendPayment,
  signInAs,
  stopPayments,
} from "./helpers";

const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });

const answer = (page: Page) =>
  page.locator("[data-slot=card]").filter({
    has: page.getByRole("heading", { name: "Answer to the payment system" }),
  });

async function openCase(page: Page, decision_id: string) {
  await page.goto(`/transactions/${decision_id}`);
  await page.getByRole("link", { name: "Go to case" }).click();
  await page.waitForURL("**/cases/*");
  await expect(page.getByLabel("Add a note")).toBeVisible();
}

async function holdPayment(request: APIRequestContext, customer: string) {
  const payment = await sendPayment(request, customer, 25_000);
  expect(payment.outcome).toBe("hold");
  return payment.decision_id;
}

test("staff approve a held payment, and see the payment system hear it", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  const decision_id = await holdPayment(request, customer);
  await signInAs(page, "analyst");
  // Newest first, because other tests open cases at the same time.
  await page.goto("/cases?status=all");
  const row = rowFor(page, customer);
  const timeLeft = row.getByText("23 hours left");
  await expect(timeLeft).toBeVisible();
  await page.setViewportSize({ width: 375, height: 760 });
  // Down to the row, but not sideways.
  await row.evaluate((element) =>
    element.scrollIntoView({ block: "center", inline: "start" }),
  );
  await expect(timeLeft).toBeInViewport({ ratio: 1 });
  await page.setViewportSize({ width: 1280, height: 720 });

  await openCase(page, decision_id);
  await expect(
    page.getByText(/^23 hours left\. Without a decision by .+ can't go ahead/),
  ).toBeVisible();
  await expect(answer(page)).toHaveCount(0);

  await button(page, "Approve").click();
  await expect(page.getByRole("alertdialog")).toContainText(
    "The payment system can then send the money.",
  );
  await button(page, "Approve payment").click();
  await dialogSaved(page);
  await expect(page.getByText(/Approved by e2e-analyst/)).toBeVisible();
  await expect(page.getByText("hours left")).toHaveCount(0);
  await expect(answer(page)).toContainText("Not asked yet");
  await expect(answer(page)).toContainText("If this was a mistake");

  // It appears without a reload.
  expect(await askStaff(request, decision_id)).toEqual(["approved", true]);
  await expect(answer(page)).toContainText(
    "Go aheadIt was told that it can send the money.",
    { timeout: 10_000 },
  );
  await expect(answer(page)).toContainText("It first asked on");
  await expect(answer(page)).not.toContainText("If this was a mistake");
});

test("a mistake can be put right before the payment system asks", async ({
  page,
  request,
}) => {
  const decision_id = await holdPayment(request, newCustomer());
  await signInAs(page, "analyst");
  await openCase(page, decision_id);
  await button(page, "Approve").click();
  await button(page, "Approve payment").click();
  await dialogSaved(page);

  await answer(page).getByRole("link", { name: "the payment's page" }).click();
  await button(page, "Mark as fraud").click();
  await page.getByLabel("Why?").fill("Wrong customer.");
  await button(page, "Save as fraud").click();
  await dialogSaved(page);
  expect(await askStaff(request, decision_id)).toEqual(["approved", false]);
  await page.getByRole("link", { name: "Go to case" }).click();
  await expect(answer(page)).toContainText(
    "Don't sendIt was told not to send the money. After the approval, the customer stopped",
  );
});

test("a rejected payment isn't sent", async ({ page, request }) => {
  const decision_id = await holdPayment(request, newCustomer());
  await signInAs(page, "analyst");
  await openCase(page, decision_id);
  await button(page, "Reject").click();
  await expect(page.getByRole("alertdialog")).toContainText(
    "The payment system is told not to send the money.",
  );
  await button(page, "Reject payment").click();
  await dialogSaved(page);
  await expect(answer(page)).toContainText(
    "Not asked yetOnce it asks, it will be told not to send the money.",
  );
  await expect(answer(page)).not.toContainText("mistake");
  expect(await askStaff(request, decision_id)).toEqual(["rejected", false]);
  await expect(answer(page)).toContainText(
    "Don't sendIt was told not to send the money.It first",
    { timeout: 10_000 },
  );
});

test("time runs out while someone is about to approve", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  const decision_id = await holdPayment(request, customer);
  await signInAs(page, "analyst");
  await openCase(page, decision_id);
  const casePage = page.url();

  // The page keeps showing what it knew, until the answer to the approval is there.
  const known = await page.request.get(
    casePage.replace("/cases/", "/api/cases/"),
  );
  const stale = await known.json();
  let late = false;
  await page.route(`**/api/cases/${casePage.split("/").at(-1)}`, (route) =>
    late ? route.continue() : route.fulfill({ json: stale }),
  );
  await button(page, "Approve").click();
  await expireCase(request, decision_id);
  await button(page, "Approve payment").click();
  await expect(page.getByRole("alertdialog")).toContainText(
    "This case has expired, so the payment didn't go ahead.",
  );
  await button(page, "Cancel").click();
  late = true;

  await expect(
    page.getByText(/^Nobody decided by .+, so the payment can't go ahead/),
  ).toBeVisible({ timeout: 10_000 });
  for (const name of ["Approve", "Reject", "Take this case"])
    await expect(button(page, name)).toHaveCount(0);
  await expect(answer(page)).toContainText("Not asked yet");
  expect(await askStaff(request, decision_id)).toEqual(["expired", false]);

  // It says nothing about fraud, until someone does.
  await answer(page).getByRole("link", { name: "the payment's page" }).click();
  await expect(page.getByText("Nobody has said yet. Mark the")).toBeVisible();
  await button(page, "Mark as genuine").click();
  await page.getByLabel("Why?").fill("They called a day later.");
  await button(page, "Save as genuine").click();
  await dialogSaved(page);
  await page.goto(casePage);
  await expect(answer(page)).toContainText("Don't send");
  await expect(answer(page)).not.toContainText("Nobody has said");

  await page.goto("/cases");
  await expect(page.getByLabel("Status")).toHaveValue("open");
  await expect(page.getByRole("table")).toBeVisible();
  await expect(rowFor(page, customer)).toHaveCount(0);
  await page.getByLabel("Status").selectOption("Expired");
  await expect(page).toHaveURL("/cases?status=expired");
  await expect(rowFor(page, customer)).toContainText("Expired");
  await expect(rowFor(page, customer)).not.toContainText("left");
});

test("a blocked payment stays blocked, whatever staff say", async ({
  page,
  request,
}) => {
  const customer = newCustomer();
  let last = await sendPayment(request, customer, 100);
  for (let sent = 1; sent < 12; sent++)
    last = await sendPayment(request, customer, 100);
  expect(last.outcome).toBe("block");
  // For a held payment this would be a reason not to approve it.
  await stopPayments(request, customer);

  await signInAs(page, "analyst");
  await openCase(page, last.decision_id);
  await expect(
    page.getByText("The payment was blocked, so it won't go ahead."),
  ).toBeVisible();
  await expect(page.getByText("left. Without")).toHaveCount(0);
  await expect(page.getByText("payments are stopped")).toHaveCount(0);
  await button(page, "Reject").click();
  await expect(page.getByRole("alertdialog")).toContainText(
    "It was blocked already, so nothing else changes.",
  );
  await button(page, "Cancel").click();
  await button(page, "Approve").click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toContainText("Approve this blocked payment?");
  await expect(dialog).toContainText("It stays blocked, so if the customer");
  await expect(dialog).not.toContainText("send the money");
  await button(page, "Approve payment").click();
  await dialogSaved(page);
  await expect(page.getByText(/Approved by e2e-analyst/)).toBeVisible();
  await expect(answer(page)).toHaveCount(0);
});

test("the time left counts down", async ({ page, request }) => {
  const decision_id = await holdPayment(request, newCustomer());
  await signInAs(page, "analyst");
  await openCase(page, decision_id);
  const url = page.url().replace("/cases/", "/api/cases/");
  const item = await (await page.request.get(url)).json();

  await page.clock.install({ time: new Date("2027-01-01T00:00:00Z") });
  let decide_by = "";
  await page.route(url, (route) =>
    route.fulfill({ json: { ...item, decide_by } }),
  );
  for (const [until, text] of [
    ["2027-01-04T00:00:30Z", "3 days left"],
    ["2027-01-03T00:00:30Z", "2 days left"],
    ["2027-01-02T23:59:59Z", "47 hours left"],
    ["2027-01-01T02:00:30Z", "2 hours left"],
    ["2027-01-01T01:59:59Z", "119 minutes left"],
    ["2027-01-01T00:01:30Z", "1 minute left"],
    ["2027-01-01T00:00:59Z", "Less than a minute left"],
  ]) {
    decide_by = until;
    await page.clock.setFixedTime(new Date("2027-01-01T00:00:00Z"));
    await page.reload();
    await expect(page.getByText(`${text}. Without`)).toBeVisible();
  }

  // Without anything new from the server.
  decide_by = "2027-01-01T00:02:30Z";
  await page.reload();
  await expect(page.getByText("2 minutes left. Without")).toBeVisible();
  await page.clock.setSystemTime(new Date("2027-01-01T00:01:00Z"));
  await page.clock.runFor(10_000);
  await expect(page.getByText("1 minute left. Without")).toBeVisible();
});
