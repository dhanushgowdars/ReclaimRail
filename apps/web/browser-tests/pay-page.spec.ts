import { readFileSync } from "node:fs";

import { type Page, expect, test } from "@playwright/test";

import { API_ENVIRONMENT, SCENARIOS_FILE } from "./environment";

// A customer: not signed in, and usually on a phone.
test.use({ storageState: { cookies: [], origins: [] }, viewport: { width: 390, height: 844 } });

type Address = { order_id: string; token: string };
const address = (name: string): Address =>
  (JSON.parse(readFileSync(SCENARIOS_FILE, "utf8")) as Record<string, Address>)[name];

/** In place of Razorpay's window. "Pay" and "Fail" do what the customer would do there. */
async function standInForCheckout(page: Page): Promise<void> {
  await page.exposeFunction("simulatedPayment", async (order_id: string, status: string) => {
    const answer = await fetch(`${API_ENVIRONMENT.SIMULATED_RAZORPAY_URL}/simulate/payments`, {
      method: "POST",
      body: JSON.stringify({ order_id, status }),
    });
    return (await answer.json()) as { id: string; signature: string };
  });
  await page.route("https://checkout.razorpay.com/**", (route) =>
    route.fulfill({
      contentType: "text/javascript",
      body: `window.Razorpay = function (options) {
        window.checkoutOptions = { key: options.key, order_id: options.order_id, amount: options.amount, retry: options.retry };
        let failed;
        this.on = (_event, handler) => { failed = handler; };
        this.open = () => {
          const box = document.createElement("dialog");
          const button = (text, act) => {
            const made = document.createElement("button");
            made.textContent = text;
            made.onclick = async () => { await act(); box.remove(); };
            box.append(made);
          };
          button("Stand-in: pay", async () => {
            const paid = await window.simulatedPayment(options.order_id, "captured");
            options.handler({ razorpay_payment_id: paid.id, razorpay_order_id: options.order_id, razorpay_signature: paid.signature });
          });
          button("Stand-in: fail", async () => {
            await window.simulatedPayment(options.order_id, "failed");
            failed();
          });
          document.body.append(box);
          box.showModal();
        };
      };`,
    }),
  );
}

const title = (page: Page, text: string) => page.getByRole("heading", { level: 1, name: text });

test("a customer finishes the payment on the original order", async ({ page }) => {
  const { token, order_id } = address("pay_address");
  const asked: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST") asked.push(new URL(request.url()).pathname);
    if (!request.url().endsWith(`/r/${token}`)) {
      expect(request.url(), "the secret goes to nobody else").not.toContain(token);
      expect(request.headers().referer ?? "").not.toContain(token);
    }
  });
  await standInForCheckout(page);
  const opened = await page.goto(`/r/${token}`);
  // The secret is gone before any script of somebody else runs.
  await expect(page).toHaveURL(/\/r\/p-[0-9a-f]{24}$/u);
  expect(opened?.headers()).toMatchObject({
    "cache-control": expect.stringContaining("no-store"),
    "referrer-policy": "strict-origin",
    "x-robots-tag": "noindex, nofollow",
  });
  await expect(page).toHaveTitle("Complete your payment");
  await page.waitForLoadState("networkidle");
  expect(asked, "reading the page opens nothing").toEqual([]);

  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("status")).toContainText("We know of no confirmed payment for this order.");
  await expect(page.getByText("Example Shop")).toBeVisible();
  await expect(page.getByText("A-1042")).toBeVisible();
  await expect(page.locator("body")).not.toContainText(/order_|pay_|rzp_/u);
  const pay = page.getByRole("button", { name: "Pay ₹" });
  await expect(pay).toBeEnabled();
  await page.screenshot({ path: "test-results/pay-page-open.png" });

  await pay.click();
  expect(await page.evaluate(() => (window as unknown as { checkoutOptions: unknown }).checkoutOptions)).toEqual({
    key: "rzp_test_Simulated", order_id, amount: 349_900, retry: { enabled: false },
  });
  // What Razorpay's script could look at: it runs in this page, with our rights.
  const visible = await page.evaluate(() => JSON.stringify([
    location.href, document.cookie, document.referrer, document.documentElement.outerHTML,
    { ...localStorage }, { ...sessionStorage }, history.state,
    performance.getEntries().map((entry) => entry.name),
  ]));
  expect(visible).toContain("/r/p-");
  expect(visible).not.toContain(token);
  // The page says "being confirmed" by itself. Only the answer shows that the report arrived.
  const [reported] = await Promise.all([
    page.waitForResponse("**/api/pay-addresses/report"),
    page.getByRole("button", { name: "Stand-in: pay" }).click(),
  ]);
  expect(reported.status()).toBe(200);
  expect(await reported.json()).toMatchObject({ answer: "being_confirmed" });
  await expect(title(page, "Your payment is being confirmed")).toBeVisible();
  await expect(page.getByRole("status")).toContainText("Please do not pay again.");
  await expect(page.getByRole("button", { name: "Pay ₹" })).toHaveCount(0);
  await page.screenshot({ path: "test-results/pay-page-confirming.png" });

  // A reload does not offer a second payment.
  await page.reload();
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(title(page, "Your payment is being confirmed")).toBeVisible();
});

test("after a failed try the server is asked before anyone can pay again", async ({ page }) => {
  const { token } = address("second_pay_address");
  await standInForCheckout(page);
  await page.goto(`/r/${token}`);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Pay ₹" }).click();
  await page.getByRole("button", { name: "Stand-in: fail" }).click();
  await expect(page.getByRole("button", { name: "Pay ₹" })).toHaveCount(0);
  // The pause between two looks at Razorpay is three seconds.
  await page.waitForTimeout(3_100);
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(title(page, "Please wait before you pay again")).toBeVisible();
});

// The answers of the server are written here, because only the behaviour of the page is of interest.
const OPEN = {
  answer: "open", title: "Your order is still open", text: "We know of no confirmed payment for this order.",
  order: { shop_name: "Example Shop", order_reference: "A-1", amount_minor: 10_000, currency: "INR" },
  checkout: { key_id: "rzp_test_Simulated", order_id: "order_stand_in" },
};

for (const [what, script] of [
  ["is blocked", null],
  ["is empty", ""],
  ["throws", "window.Razorpay = function () { throw new Error('stand-in'); };"],
] as const) {
  test(`the customer is not stuck when Checkout ${what}`, async ({ page }) => {
    await page.route("**/api/pay-addresses/open", (route) => route.fulfill({ json: OPEN }));
    await page.route("https://checkout.razorpay.com/**", (route) =>
      script === null ? route.abort() : route.fulfill({ contentType: "text/javascript", body: script }));
    await page.goto(`/r/${"y".repeat(43)}`);
    await page.getByRole("button", { name: "Continue" }).click();
    if (script !== null) await page.getByRole("button", { name: "Pay ₹" }).click();
    const wayOut = page.getByRole("button", { name: script ? "Continue" : "Reload the page" });
    await expect(wayOut).toBeEnabled();
    await wayOut.click();
    await expect(page.getByRole("button").first()).toBeVisible();
  });
}

test("one more sentence stands on an open page only", async ({ page }) => {
  const hint = "You can also pay in another way.";
  let answer: object = { ...OPEN, hint };
  await page.route("**/api/pay-addresses/open", (route) => route.fulfill({ json: answer }));
  await standInForCheckout(page);
  await page.goto(`/r/${"y".repeat(43)}`);
  await expect(page.getByText(hint)).toHaveCount(0);
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("status")).toContainText(hint);

  // The same page without it, and one that is closed although a hint came along.
  answer = OPEN;
  await page.reload();
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("status")).toContainText(OPEN.text);
  await expect(page.getByText(hint)).toHaveCount(0);
  answer = { ...OPEN, answer: "closed", checkout: null, hint };
  await page.reload();
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("status")).toContainText(OPEN.text);
  await expect(page.getByText(hint)).toHaveCount(0);
});

test("a lost report never offers a second payment", async ({ page }) => {
  await page.route("**/api/pay-addresses/open", (route) => route.fulfill({ json: OPEN }));
  let reports = 0;
  await page.route("**/api/pay-addresses/report", (route) => { reports += 1; return route.abort(); });
  await page.route("https://checkout.razorpay.com/**", (route) => route.fulfill({
    contentType: "text/javascript",
    body: `window.Razorpay = function (options) { this.on = () => {}; this.open = () => options.handler(
      { razorpay_payment_id: "pay_x", razorpay_order_id: options.order_id, razorpay_signature: "s" }); };`,
  }));
  await page.goto(`/r/${"y".repeat(43)}`);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Pay ₹" }).click();
  await expect.poll(() => reports, { timeout: 15_000 }).toBe(3);
  await expect(title(page, "Your payment is being confirmed")).toBeVisible();
  await expect(page.getByRole("button", { name: "Pay ₹" })).toHaveCount(0);
});

test("a damaged address is not carried into another page", async ({ request }) => {
  for (const damaged of [`${"z".repeat(43)}.`, `${"z".repeat(43)}%2F`, `${"z".repeat(43)}/more`]) {
    const response = await request.get(`/r/${damaged}`, { maxRedirects: 0 });
    expect(response.status()).toBe(404);
    expect(JSON.stringify(response.headers()) + (await response.text())).not.toContain("zzz");
  }
});

test("an unknown address says nothing, and everything else stays closed", async ({ page }) => {
  await page.goto(`/r/${"x".repeat(43)}`);
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(title(page, "Page not found")).toBeVisible();
  await expect(page.getByRole("button")).toHaveCount(0);

  await page.route("**/api/pay-addresses/open", (route) => route.abort());
  await page.reload();
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(title(page, "We cannot check this order right now")).toBeVisible();

  // A path below an address is refused as a damaged address, see above.
  for (const closed of ["/cases", "/r"]) {
    await page.goto(closed);
    await expect(page.getByRole("heading", { name: "ReclaimRail access" })).toBeVisible();
  }
  const foreign = await page.request.post("/api/pay-addresses/open", {
    data: { page: `p-${"0".repeat(24)}` }, headers: { Origin: "https://elsewhere.example" },
  });
  expect(foreign.status()).toBe(403);

  // The name of a page opens nothing without the secret.
  await page.unroute("**/api/pay-addresses/open");
  await page.goto(`/r/p-${"0".repeat(24)}`);
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(title(page, "Please open the link again")).toBeVisible();
});
