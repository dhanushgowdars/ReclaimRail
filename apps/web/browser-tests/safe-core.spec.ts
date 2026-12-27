import { readFileSync } from "node:fs";

import { type Locator, type Page, expect, test } from "@playwright/test";

import { SCENARIOS_FILE } from "./environment";

type Scenario = { case_id: string; tail: string; account_id: string };

const scenario = (name: string): Scenario =>
  (JSON.parse(readFileSync(SCENARIOS_FILE, "utf8")) as Record<string, Scenario>)[name];

async function openCase(page: Page, name: string) {
  const found = scenario(name);
  await page.goto(`/cases/${found.case_id}`);
  const purchase = page.getByRole("region", { name: "This purchase" });
  await expect(purchase).toBeVisible();
  return { purchase, payment: (letter: string) => `pay_${letter}_${found.tail}` };
}

const totals = (page: Page) => page.getByRole("navigation", { name: "Totals" });

test("the case page shows every payment try across both orders, and why we wait", async ({ page }) => {
  const { purchase, payment } = await openCase(page, "two_orders_and_an_uncertain_failure");

  await expect(purchase.getByRole("heading", { name: "Every payment try (3) across 2 orders" })).toBeVisible();
  const tries = purchase.getByRole("list", { name: "Every payment try" }).getByRole("listitem");
  await expect(tries).toHaveCount(3);
  for (const [index, letter] of ["a", "b", "c"].entries()) {
    await expect(tries.nth(index)).toContainText(payment(letter));
    await expect(tries.nth(index)).toContainText("Failed");
  }
  await expect(tries.nth(0)).toContainText("Started this recovery");
  await expect(tries.nth(2)).toContainText("may still go through");
  await expect(purchase.getByRole("list", { name: "Why no new link is sent now" })).toContainText(
    "Razorpay's failure is not final yet. The payment may still go through. We keep checking until",
  );
  await expect(purchase).toContainText("0 of 3 recovery attempts used");
});

test("an approval that no longer matches the facts is shown as cancelled, with the change", async ({ page }) => {
  const { purchase, payment } = await openCase(page, "approval_changed");
  const approval = purchase.getByRole("group", { name: "Approval validity" });

  await expect(approval).toContainText("This approval can no longer be used");
  await approval.getByText(/What changed/).click();
  await expect(approval).toContainText(`Payment ${payment("b")}: status: none → Failed`);

  await page.goto("/reviews");
  await expect(
    page.getByRole("region", { name: "Approvals cancelled because something changed" }),
  ).toContainText(/Something changed after this was shown for approval\. .*: status: none → Failed/);
});

test("a reviewer approves a link and sees how long the approval is valid", async ({ page }) => {
  await page.goto("/reviews");
  const { case_id: caseId } = scenario("approval_waiting");
  const card = page.getByRole("article").filter({ has: page.locator(`a[href="/cases/${caseId}"]`) });
  await expect(card).toContainText("If any of them changes, it is cancelled.");
  const approve = card.getByRole("button", { name: "Approve recorded action" });
  await expect(approve).toBeDisabled();
  await card.getByLabel("Decision reason").fill("The customer still wants the order");
  await approve.click();
  await expect(card).toHaveCount(0);

  const { purchase } = await openCase(page, "approval_waiting");
  await expect(purchase.getByRole("group", { name: "Approval validity" })).toContainText(
    /Approved, valid until [\s\S]*The customer still wants the order/,
  );
});

test("a person settles a link that Razorpay never confirmed", async ({ page }) => {
  const { purchase } = await openCase(page, "unconfirmed_link");
  const link = purchase.getByRole("group", { name: "Unconfirmed link" });
  await expect(link).toContainText("3 searches found nothing");
  await expect(link).toContainText("no second link will be sent");
  await expect(link.getByRole("button", { name: "There is no link" })).toBeDisabled();

  await link.getByLabel("Reason").fill("Looked in the Dashboard, nothing there");
  await link.getByRole("button", { name: "There is no link" }).click();

  await expect(link).toHaveCount(0);
});

test("a withdrawn link is never shown as recovered money", async ({ page }) => {
  const { purchase, payment } = await openCase(page, "link_withdrawn");
  await expect(purchase.getByRole("heading", { level: 2 })).toHaveText(
    "Paid by the customer without the recovery link",
  );
  await expect(purchase).toContainText(payment("b"));
  await page.getByRole("tab", { name: "Outcome & audit" }).click();
  await expect(page.getByRole("tabpanel")).toContainText("Link withdrawn. This is not recovered revenue");
  await expect(page.locator("body")).not.toContainText(/duplicate collection prevented/i);
});

test("a double payment claims nothing until a person has checked it", async ({ page }) => {
  const { purchase, payment } = await openCase(page, "double_payment");
  await expect(purchase.getByRole("heading", { level: 2 })).toHaveText(
    "This purchase may have been paid twice",
  );
  await expect(purchase).toContainText(`${payment("link")} and ${payment("b")} both succeeded`);
  await page.getByRole("tab", { name: "Outcome & audit" }).click();
  await expect(page.getByRole("tabpanel")).toContainText("Possible double payment. Nothing is claimed yet");
});

test("a payment on a second order that the shop registered stops recovery", async ({ page }) => {
  const { purchase, payment } = await openCase(page, "second_order_registered");
  const second = `order_second_${scenario("second_order_registered").tail}`;

  await expect(purchase.getByRole("heading", { level: 2 })).toHaveText(
    "Paid by the customer without the recovery link",
  );
  const orders = purchase.getByRole("group", { name: "Orders we know" });
  await expect(orders).toContainText("The shop registered 2 orders of this purchase.");
  await expect(orders).toContainText("we cannot see a payment on it");
  const row = orders.getByRole("listitem").filter({ hasText: second });
  await expect(row).toContainText("Confirmed by Razorpay");
  await expect(row).toContainText("Its payment tries are in the list below");
  const paid = purchase
    .getByRole("list", { name: "Every payment try" })
    .getByRole("listitem")
    .filter({ hasText: payment("b") });
  await expect(paid).toContainText("Captured");
});

test("a purchase without registered orders says so", async ({ page }) => {
  const { purchase } = await openCase(page, "two_orders_and_an_uncertain_failure");
  const orders = purchase.getByRole("group", { name: "Orders we know" });
  await expect(orders).toContainText("The shop has not registered an order of this purchase with us.");
  await expect(orders).toContainText("2 orders are known only from a payment try.");
});

test("a person decides about a registered order that does not fit", async ({ page }) => {
  const { purchase } = await openCase(page, "registered_order_needs_person");
  const orders = purchase.getByRole("group", { name: "Orders we know" });
  const reasons = purchase.getByRole("list", { name: "Why no new link is sent now" });

  await expect(orders).toContainText("The order at Razorpay names another purchase.");
  await expect(reasons).toContainText("The shop told us about an order that is not settled yet.");
  await orders.getByText(/^Decide about order_second_/).click();
  await expect(orders).toContainText("No decision here marks anything as paid.");

  await page.setViewportSize({ width: 390, height: 844 });
  for (const item of await orders.getByRole("listitem").all()) {
    const card = await item.boundingBox();
    const block = await orders.boundingBox();
    expect(card && block && card.x >= block.x && card.x + card.width <= block.x + block.width + 1).toBe(true);
  }
  await orders.getByLabel("Reason").fill("The shop typed the wrong number");
  await orders.getByRole("button", { name: "Ignore this report" }).click();

  await expect(orders).toContainText("The shop registered 1 order of this purchase.");
  await expect(purchase).not.toContainText("The shop told us about an order that is not settled yet.");
  await expect(purchase.getByRole("heading", { level: 2 })).toHaveText("Not paid yet");
});

test("every total opens to exactly the purchases behind it", async ({ page }) => {
  await page.goto("/outcomes");
  const expected = [
    ["Recovered", "₹3,499", ["recovered"]],
    ["Link withdrawn", "₹6,998", ["link_withdrawn", "second_order_registered"]],
    ["Possible double payment", "₹3,499", ["double_payment"]],
  ] as const;
  for (const [label, amount, names] of expected) {
    const total = totals(page).getByRole("link", { name: new RegExp(`^${label}`) });
    await expect(total).toContainText(amount);
    await expect(total).toContainText(names.length === 1 ? "1 purchase." : `${names.length} purchases.`);
    await total.click();
    const rows = page.getByRole("list", { name: `${label} purchases` }).getByRole("listitem");
    await expect(rows).toHaveCount(names.length);
    for (const name of names) {
      await expect(rows.locator(`a[href="/cases/${scenario(name).case_id}"]`)).toHaveCount(1);
    }
  }
  await totals(page).getByRole("link", { name: /^Still unpaid/ }).click();
  const list = page.getByRole("region", { name: "Outcome evidence" });
  await expect(list.getByRole("button", { name: "Recovered (1)" })).toBeVisible();
  await expect(list.getByRole("button", { name: "Possible double payment (1)" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Still unpaid: 10 purchases" })).toBeVisible();
  await expect(totals(page).getByRole("link", { name: /^Still unpaid/ })).toContainText("₹34,990");
});

test("the case page works on a phone without sideways scrolling", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const { purchase } = await openCase(page, "two_orders_and_an_uncertain_failure");
  await expect(purchase.getByRole("listitem").first()).toBeVisible();
  const box = await purchase.boundingBox();
  expect(box && box.x >= 0 && box.x + box.width <= 390).toBe(true);
});

test("decisions without a signed-in reviewer are refused", async ({ browser }) => {
  const visitor = await browser.newContext({ storageState: { cookies: [], origins: [] } });
  const page = await visitor.newPage();
  await page.goto("/access");
  const status = await page.evaluate(async () => {
    const response = await fetch("/api/recovery/stops", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ operator_id: "someone", reason: "not signed in" }),
    });
    return response.status;
  });
  expect(status).toBe(401);
  await visitor.close();
});

const contactOf = (purchase: Locator) => purchase.getByRole("group", { name: "Contact with the customer" });

test("a reminder is planned for the same link, and a stop ends it at once", async ({ page }) => {
  const { purchase } = await openCase(page, "reminder_planned");
  const contact = contactOf(purchase);
  await expect(contact.getByRole("heading")).toContainText("Allowed");
  await expect(contact).toContainText("1 of 2 messages sent");
  await expect(contact).toContainText(/Reminder: planned for .* for the same link/);

  await contact.getByText("Record what the customer said").click();
  const stop = contact.getByRole("button", { name: "Customer said stop" });
  await expect(stop).toBeDisabled();
  await contact.getByLabel("Reason").fill("Customer phoned and asked us to stop");
  await stop.click();

  await expect(contact.getByRole("heading")).toContainText("Customer said stop");
  await expect(contact).toContainText("No reminder: The customer asked us to stop.");
  await contact.getByText(/What was recorded/).click();
  await expect(contact.getByRole("list", { name: "Recorded answers" }).getByRole("listitem").first()).toContainText(
    "Stop for all messages",
  );
});

test("a sent reminder is the last message", async ({ page }) => {
  const { purchase } = await openCase(page, "reminder_sent");
  await expect(contactOf(purchase)).toContainText("2 of 2 messages sent");
  await expect(contactOf(purchase)).toContainText(/Reminder: sent on .* No more messages will follow/);
});

test("without permission no link is made until someone records a yes", async ({ page }) => {
  const { purchase } = await openCase(page, "no_permission");
  const contact = contactOf(purchase);
  await expect(contact.getByRole("heading")).toContainText("Not allowed");
  await expect(contact).toContainText("so no link is made. Recovery ends on");
  await contact.getByText("Record what the customer said").click();
  await contact.getByLabel("Reason").fill("Customer agreed on the phone");
  await contact.getByRole("button", { name: "Agreed to SMS" }).click();
  await expect(contact.getByRole("heading")).toContainText("Allowed");
});

// Last on purpose: this stops recovery for every case in the database.
test("an emergency stop shows everywhere and can be released", async ({ page }) => {
  await page.goto("/safety-controls");
  const stops = page.getByRole("region", { name: "Emergency stop" });
  await expect(stops.getByRole("heading", { name: "Recovery is running" })).toBeVisible();
  const stopAll = stops.getByRole("button", { name: "Stop all recovery" });
  await expect(stopAll).toBeDisabled();
  await stops.getByLabel("Reason").fill("Browser test stop");
  await stopAll.click();
  await expect(stops.getByRole("heading", { name: "All recovery is stopped" })).toBeVisible();

  await page.goto("/");
  await expect(page.getByRole("alert").filter({ hasText: "Emergency stop active" })).toBeVisible();
  const { purchase } = await openCase(page, "two_orders_and_an_uncertain_failure");
  await expect(purchase.getByRole("list", { name: "Why no new link is sent now" })).toContainText(
    "All recovery is stopped by an emergency stop.",
  );

  await page.goto("/safety-controls");
  await stops.getByLabel("Reason").fill("Test finished");
  await stops.getByRole("button", { name: "Release: All recovery" }).click();
  await expect(stops.getByRole("heading", { name: "Recovery is running" })).toBeVisible();
});

test("no page claims an AI while fixed rules decide", async ({ page }) => {
  const found = scenario("two_orders_and_an_uncertain_failure");
  const pages = ["/", "/payment-lab", "/intelligence", "/safety-controls", "/cases", "/reviews", "/evaluations"];
  for (const address of [...pages, `/cases/${found.case_id}`]) {
    await page.goto(address);
    await expect(page.locator('main[aria-busy="true"]')).toHaveCount(0);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.locator("body")).not.toContainText(/gemini|groq|AI recommend|AI proposes|AI decision|AI diagnosis/i);
    // Test Mode is never called live. "Live Test Mode run" may stay: it says both.
    await expect(page.locator("body")).not.toContainText(/provider-live|\bLIVE\b/);
  }
  await expect(page.getByRole("link", { name: "Demo TEST MODE" })).toHaveAttribute("href", "/payment-lab");
  await page.getByRole("tab", { name: "Decision & policy" }).click();
  await expect(page.locator("body")).toContainText("No AI investigation ran");

  await openCase(page, "recovered");
  await page.getByRole("tab", { name: "Decision & policy" }).click();
  await expect(page.locator("body")).toContainText("Decided by rules");
  await expect(page.locator("body")).toContainText("Fixed rules made this plan. No AI was asked.");
});

test("a stored investigation names the provider and model that ran it", async ({ page }) => {
  await openCase(page, "approval_waiting");
  await page.getByRole("tab", { name: "Decision & policy" }).click();
  await expect(page.locator("body")).toContainText("AI-assisted investigation, advice only (Groq, example-model)");
  await expect(page.locator("body")).toContainText("Decided by rules");
  await expect(page.locator("body")).not.toContainText(/gemini/i);
});
