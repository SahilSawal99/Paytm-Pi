import {
  type APIRequestContext,
  type Browser,
  expect,
  type Page,
  test,
} from "@playwright/test";

import type { AiSummaryState } from "../lib/types";
import { dialogSaved, newCustomer, sendPayment, signInAs } from "./helpers";
import { E2E_USERS } from "./users";

// These tests use the real program that writes summaries, with a pretend Claude that needs a second.

const ANALYST = E2E_USERS.analyst.email;

const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });

const card = (page: Page) =>
  page.locator("[data-slot=card]").filter({
    has: page.getByRole("heading", { name: "AI summary", includeHidden: true }),
  });

const says = (page: Page) => card(page).getByRole("status");

/** A payment that waits for staff. */
async function hold(
  request: APIRequestContext,
  customer: string,
  rupees: number,
  payee?: string,
) {
  const payment = await sendPayment(request, customer, rupees, payee);
  expect(payment.outcome).toBe("hold");
  return payment.decision_id;
}

async function openCase(page: Page, decision_id: string) {
  await page.goto(`/transactions/${decision_id}`);
  await page.getByRole("link", { name: "Go to case" }).click();
  await page.waitForURL("**/cases/*");
  await expect(page.getByLabel("Add a note")).toBeVisible();
}

async function openToo(browser: Browser, page: Page) {
  const other = await browser.newPage();
  await signInAs(other, "admin");
  await other.goto(page.url());
  await expect(card(other)).toBeVisible();
  return other;
}

/** Answers for the server from now on. What it said first is changed by what a test needs. */
async function pretendState(page: Page, change: Partial<AiSummaryState>) {
  const state: AiSummaryState = {
    can_ask: true,
    waiting: false,
    problem: null,
    summary: null,
    ...change,
  };
  await page.unroute("**/api/cases/*/summary");
  await page.route("**/api/cases/*/summary", (route) =>
    route.request().method() === "GET"
      ? route.fulfill({ json: state })
      : route.fulfill({
          status: 409,
          json: { detail: "AI summaries are switched off at the moment." },
        }),
  );
}

const written = (change: Partial<NonNullable<AiSummaryState["summary"]>>) => ({
  id: "2f0c0f6e-6f57-4f43-9d0f-1f4b8a1f7a11",
  requested_by: ANALYST,
  written_at: new Date().toISOString(),
  what_happened: "Two payments were held.",
  unusual: "Both are larger than before.",
  check_first: "Ask who payee A is.",
  names: { "payee A": "asha@bank", "device A": "dev_1" },
  payments: 2,
  open_payments: 2,
  out_of_date: false,
  ...change,
});

test("staff ask for a summary, and all of them see it until the payments change", async ({
  page,
  request,
  browser,
}) => {
  const customer = newCustomer();
  const first = await hold(request, customer, 25_000);
  await hold(request, customer, 30_000);
  await signInAs(page, "analyst");
  await openCase(page, first);
  await expect(says(page)).toHaveText(
    "Claude can describe this customer's open payments and what is unusual. It gets the amounts, rules and other facts, but no IDs, names or notes.",
  );
  const other = await openToo(browser, page);

  await button(page, "Summarise").click();
  await expect(says(page)).toContainText("Claude is writing a summary.");
  await expect(button(page, "Writing…")).toHaveAttribute(
    "aria-disabled",
    "true",
  );
  for (const each of [page, other]) {
    await expect(card(each)).toContainText(
      "This is only a pretend summary. Waiting for a decision by staff: 2 payments, together ₹55,000",
      { timeout: 10_000 },
    );
    await expect(says(each)).toHaveText(
      "Written by AI from the facts about the customer's open payments. It can be wrong.",
    );
    await expect(card(each)).toContainText("₹25,000 to payee A from device A.");
    await expect(card(each)).toContainText(`${ANALYST} asked for it.`);
    // Nobody pays for the same one twice.
    await expect(card(each).getByRole("button")).toHaveCount(0);
  }
  // Only the page knows who that is.
  await expect(
    card(page).getByRole("link", { name: "payee_7" }),
  ).toHaveAttribute("href", "/accounts/payee_7");
  await expect(
    card(page).getByRole("link", { name: `dev_${customer}` }),
  ).toHaveAttribute("href", `/devices/dev_${customer}`);

  await hold(request, customer, 22_000);
  for (const each of [page, other]) {
    await expect(card(each)).toContainText("Out of date", { timeout: 10_000 });
    await expect(says(each)).toHaveText(
      "Other payments are open now than when this was written.",
    );
    await expect(card(each)).toContainText("It can be wrong.");
    await expect(card(each)).toContainText("₹55,000");
  }
  await button(other, "Write a new one").click();
  // The old one stays until the new one is there.
  await expect(says(other)).toContainText("Claude is writing a summary.");
  await expect(card(other)).toContainText("₹55,000");
  for (const each of [page, other]) {
    await expect(card(each)).toContainText("3 payments, together ₹77,000", {
      timeout: 10_000,
    });
    await expect(card(each)).not.toContainText("Out of date");
    await expect(card(each)).not.toContainText("₹55,000");
  }

  // Staff still decide themselves.
  await button(page, "Reject").click();
  await button(page, "Reject payment").click();
  await dialogSaved(page);
  await expect(card(page)).toContainText("Out of date");

  await other.route("**/api/audit-log?*", (route) =>
    route.continue({ url: `${route.request().url()}&page_size=100` }),
  );
  await other.goto("/audit?category=case");
  await expect(
    other.getByRole("link", {
      name: `Asked for an AI summary about ${customer}`,
    }),
  ).toHaveCount(2);
  await other.close();
});

test("nothing is sent if an ID is in the facts, and the page says so", async ({
  page,
  request,
}) => {
  // The same digits are in the amount.
  const decision_id = await hold(request, newCustomer(), 25_000, "25");
  await signInAs(page, "analyst");
  await openCase(page, decision_id);
  await expect(says(page)).toContainText("this customer's open payment and");
  await button(page, "Summarise").click();
  await expect(says(page)).toContainText(
    "There is no summary. An ID was in the facts, so nothing was sent to Claude.",
    { timeout: 10_000 },
  );
  await expect(button(page, "Try again")).toBeVisible();
});

test("it can be asked for with the keyboard, also on a phone", async ({
  page,
  request,
}) => {
  const decision_id = await hold(request, newCustomer(), 25_000);
  await signInAs(page, "analyst");
  await page.setViewportSize({ width: 375, height: 760 });
  await openCase(page, decision_id);
  await button(page, "Summarise").focus();
  await page.keyboard.press("Enter");
  await expect(button(page, "Writing…")).toBeFocused();
  // It's already being written.
  await page.keyboard.press("Enter");
  await expect(card(page)).toContainText("pretend summary", {
    timeout: 10_000,
  });
  await expect(page.getByRole("heading", { name: "AI summary" })).toBeFocused();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    ),
  ).toBe(false);

  await button(page, "Reject").click();
  await button(page, "Reject payment").click();
  await dialogSaved(page);
  await expect(says(page)).toHaveText(
    "None of these payments is open any more.",
  );
  await expect(card(page)).toContainText("pretend summary");
  await expect(card(page)).toContainText("It can be wrong.");
  await expect(card(page)).not.toContainText("Out of date");
  await expect(card(page).getByRole("button")).toHaveCount(0);
});

test("the page says why there is no summary, and only offers what works", async ({
  page,
  request,
}) => {
  const decision_id = await hold(request, newCustomer(), 25_000);
  await signInAs(page, "analyst");
  // Switched off, so there is nothing to try again.
  await pretendState(page, { can_ask: false, problem: "unreachable" });
  await openCase(page, decision_id);
  await expect(page.getByRole("heading", { name: "Event" })).toBeVisible();
  await expect(card(page)).toHaveCount(0);

  await pretendState(page, { can_ask: false, problem: "nothing_open" });
  await expect(says(page)).toHaveText(
    "There is no summary. The payments were decided before it was written.",
    { timeout: 10_000 },
  );
  await expect(card(page).getByRole("button")).toHaveCount(0);

  await pretendState(page, { problem: "too_late" });
  await expect(says(page)).toHaveText(
    "There is no summary. It took too long.",
    { timeout: 10_000 },
  );
  await expect(button(page, "Try again")).toBeVisible();

  // An old one is still worth reading.
  const old = written({ out_of_date: true, open_payments: 14, payments: 10 });
  await pretendState(page, { problem: "unreachable", summary: old });
  await expect(says(page)).toHaveText(
    "There is no new summary. Claude couldn't be reached. Try again in a moment.",
    { timeout: 10_000 },
  );
  await expect(card(page)).toContainText("Both are larger than before.");
  await expect(card(page)).toContainText("It can be wrong.");
  await expect(card(page)).toContainText(
    "about the 10 most urgent of 14 open payments.",
  );
  await expect(
    card(page).getByRole("link", { name: "asha@bank" }),
  ).toHaveAttribute("href", "/accounts/asha%40bank");

  // Switched off since the page was loaded.
  await button(page, "Try again").click();
  await expect(card(page).getByRole("alert")).toHaveText(
    "AI summaries are switched off at the moment.",
  );

  // The payments are the same again as when the old one was written.
  await pretendState(page, {
    can_ask: false,
    problem: "unreachable",
    summary: written({}),
  });
  await expect(says(page)).toHaveText(/^Written by AI/, { timeout: 10_000 });
  await expect(card(page).getByRole("alert")).toHaveCount(0);
  await expect(card(page)).not.toContainText("Out of date");
  await expect(card(page)).not.toContainText("most urgent");
});

test("the rest of the page works when the summary can't be loaded", async ({
  page,
  request,
}) => {
  const decision_id = await hold(request, newCustomer(), 25_000);
  await signInAs(page, "analyst");
  await page.route("**/api/cases/*/summary", (route) => route.abort());
  await openCase(page, decision_id);
  await expect(page.getByText("Couldn't load the AI summary.")).toBeVisible({
    timeout: 20_000,
  });
  await expect(button(page, "Approve")).toBeEnabled();
  await page.unroute("**/api/cases/*/summary");
  await expect(button(page, "Summarise")).toBeVisible({ timeout: 10_000 });
});
