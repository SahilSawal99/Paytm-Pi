import { expect, type Page, test } from "@playwright/test";

import {
  endCheck,
  newCustomer,
  reportPayment,
  rowFor,
  sendPayment,
  signInAs,
  stopPayments,
} from "./helpers";

/**
 * Customers who have paid their garage before, so a large payment to it is challenged and not
 * held. Added by the server that runs these tests. Each is used by one test.
 */
const [WATCHED, SORTED] = ["e2e_shopper_1", "e2e_shopper_2"];
const GARAGE = "e2e_garage";

const card = (page: Page) =>
  page
    .locator("[data-slot=card]")
    .filter({ has: page.getByRole("heading", { name: "Extra check" }) });

test("a payment's page shows how its extra check ended", async ({
  page,
  request,
}) => {
  const payment = await sendPayment(request, WATCHED, 60_000, GARAGE);
  expect(payment.outcome).toBe("challenge");
  await signInAs(page, "analyst");
  await page.goto(`/transactions/${payment.decision_id}`);
  await expect(card(page)).toContainText("No result");
  await expect(card(page)).toContainText("Until then, the payment counts as sent.");

  // The result shows up by itself.
  expect(await endCheck(request, payment.decision_id, "failed")).toBe(false);
  await expect(card(page)).toContainText(
    /FailedThe payment didn't go ahead\.Reported by the client, /,
    { timeout: 15_000 },
  );
  // It says nothing about who was paying.
  await expect(page.getByText("Nobody has said yet.")).toBeVisible();

  // Now a smaller amount needs a check as well.
  const next = await sendPayment(request, WATCHED, 100, GARAGE);
  await page.goto(`/transactions/${next.decision_id}`);
  await expect(
    page.getByText("1 extra check not passed in 24 hours"),
  ).toBeVisible();
  await expect(card(page)).toContainText("No result");

  const allowed = await sendPayment(request, newCustomer(), 100);
  await page.goto(`/transactions/${allowed.decision_id}`);
  await expect(page.getByText("No rule matched")).toBeVisible();
  await expect(card(page)).toHaveCount(0);
});

test("payments can be found by how their extra check ended", async ({
  page,
  request,
}) => {
  // Different amounts, to tell them apart in the list.
  const pay = async (rupees: number) =>
    (await sendPayment(request, SORTED, rupees, GARAGE)).decision_id;
  await pay(61_000);
  const [passed, failed, silent, late] = [
    await pay(62_000),
    await pay(63_000),
    await pay(64_000),
    await pay(65_000),
  ];
  expect(await endCheck(request, passed, "passed")).toBe(true);
  await endCheck(request, failed, "failed");
  await endCheck(request, silent, "no_answer");
  await stopPayments(request, SORTED);
  expect(await endCheck(request, late, "passed")).toBe(false);
  await reportPayment(request, passed, "fraud");
  await reportPayment(request, failed, "fraud");

  await signInAs(page, "analyst");
  await page.goto(`/transactions?customer=${SORTED}&outcome=challenge`);
  await expect(page.getByText("1–5 of 5")).toBeVisible();
  for (const [amount, text] of [
    ["₹61,000", "ChallengeNo result"],
    ["₹62,000", "ChallengePassed"],
    ["₹63,000", "ChallengeFailed"],
    ["₹64,000", "ChallengeNo answer"],
    ["₹65,000", "ChallengeStopped by the customer"],
  ])
    await expect(rowFor(page, amount)).toContainText(text);

  for (const [choice, amounts] of [
    ["No result", ["₹61,000"]],
    ["Passed", ["₹62,000"]],
    ["Failed or no answer", ["₹64,000", "₹63,000"]],
    ["Stopped by the customer", ["₹65,000"]],
  ] as const) {
    await page.getByLabel("Extra check").selectOption(choice);
    await expect(
      page.getByText(`1–${amounts.length} of ${amounts.length}`),
    ).toBeVisible();
    for (const amount of amounts)
      await expect(rowFor(page, amount)).toBeVisible();
  }

  await rowFor(page, "₹65,000").getByRole("link").click();
  await expect(card(page)).toContainText(
    "the customer had stopped their payments by then",
  );

  // Results leads to the same payments.
  await page.goto("/results?range=24h");
  await page.getByRole("link", { name: "Passed the extra check" }).click();
  await expect(page).toHaveURL(
    "/transactions?verdict=fraud&check=passed&range=24h",
  );
  await expect(page.getByLabel("Extra check")).toHaveValue("passed");
  await expect(rowFor(page, "₹62,000")).toBeVisible();
  await page.goBack();
  await page.getByRole("link", { name: "Failed or didn't answer" }).click();
  // Results has a row with the same amount, so wait for the list.
  await expect(page).toHaveURL(
    "/transactions?verdict=fraud&check=not_passed&range=24h",
  );
  await expect(rowFor(page, "₹63,000")).toBeVisible();
  await page.goBack();
  await page
    .getByRole("link", { name: "See payments stopped by the check" })
    .click();
  await expect(page).toHaveURL("/transactions?check=not_passed&range=24h");
  await expect(rowFor(page, "₹64,000")).toBeVisible();
});
