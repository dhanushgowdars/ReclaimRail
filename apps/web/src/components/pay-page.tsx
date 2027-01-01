"use client";

import Script from "next/script";
import { useRef, useState } from "react";

import { formatMoney } from "@/lib/presentation";
import { CHECKOUT_SCRIPT, type CheckoutAnswer, type RazorpayOptions } from "@/lib/razorpay-checkout";

/** One answer of the server. Its words are fixed there (contracts, section 36). */
type Page = {
  answer:
    | "open" | "already_paid" | "being_confirmed" | "wait"
    | "cannot_check" | "closed" | "expired" | "not_found";
  title: string;
  text: string;
  order: {
    shop_name: string;
    order_reference: string | null;
    amount_minor: number;
    currency: string;
  } | null;
  checkout: { key_id: string; order_id: string } | null;
  /** One more fixed sentence, only on an open page. */
  hint?: string;
};
type Shown = Pick<Page, "title" | "text"> & Partial<Page>;

// The same words as the server uses, for the moments when it cannot be reached.
const CANNOT_CHECK: Shown = {
  title: "We cannot check this order right now",
  text: "To be safe, no payment is possible at the moment. Please try again in a few minutes.",
};
const BEING_CONFIRMED: Shown = {
  answer: "being_confirmed",
  title: "Your payment is being confirmed",
  text: "A payment for this order is still being confirmed. Please do not pay again.",
};
const OPEN_THE_LINK_AGAIN: Page = {
  answer: "not_found",
  title: "Please open the link again",
  text: "Use the link that the shop gave you. This browser must accept cookies for this page.",
  order: null,
  checkout: null,
};
// A page that stands open for longer asks again before Checkout opens.
const ANSWER_GOOD_FOR_MILLISECONDS = 20_000;
const REPORT_TRIES = 3;
const CAN_CHANGE = new Set<string | undefined>([undefined, "being_confirmed", "wait", "cannot_check"]);

async function ask(path: "open" | "report", body: object): Promise<Page | null> {
  try {
    const response = await fetch(`/api/pay-addresses/${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
    });
    // The secret of the address is gone, for example because the browser keeps no cookies.
    if (response.status === 401) return OPEN_THE_LINK_AGAIN;
    return response.ok ? ((await response.json()) as Page) : null;
  } catch {
    return null;
  }
}

export function PayPage({ page: name }: { page: string }) {
  const [shown, setShown] = useState<Shown | null>(null);
  const [order, setOrder] = useState<Page["order"]>(null);
  const [busy, setBusy] = useState(false);
  const [scriptReady, setScriptReady] = useState(false);
  const [scriptFailed, setScriptFailed] = useState(false);
  const answeredAt = useRef(0);

  function show(page: Page | null, otherwise: Shown = CANNOT_CHECK): void {
    answeredAt.current = page?.answer === "open" ? Date.now() : 0;
    if (page?.order) setOrder(page.order);
    setShown(page ?? otherwise);
  }

  // Only a press asks. A robot that previews the address opens nothing.
  async function check(): Promise<Page | null> {
    setBusy(true);
    const page = await ask("open", { page: name });
    show(page);
    setBusy(false);
    return page;
  }

  async function report(answer: CheckoutAnswer): Promise<void> {
    setBusy(true);
    show(null, BEING_CONFIRMED);
    let page: Page | null = null;
    for (let attempt = 0; page === null && attempt < REPORT_TRIES; attempt += 1) {
      if (attempt > 0) await new Promise((done) => setTimeout(done, attempt * 2000));
      page = await ask("report", {
        page: name,
        razorpay_payment_id: answer.razorpay_payment_id,
        razorpay_signature: answer.razorpay_signature,
      });
    }
    // Lost on the way: Razorpay still tells the server. The customer must not pay twice.
    show(page, BEING_CONFIRMED);
    setBusy(false);
  }

  async function pay(): Promise<void> {
    const fresh = Date.now() - answeredAt.current < ANSWER_GOOD_FOR_MILLISECONDS;
    const page = fresh ? (shown as Page) : await check();
    if (page?.answer !== "open" || !page.checkout || !page.order) return;
    // A blocker may answer with an empty script.
    if (!window.Razorpay) return setScriptFailed(true);

    let settled = false;
    // Each answer is good for one Checkout.
    answeredAt.current = 0;
    setBusy(true);
    const askAgain = () => {
      if (settled) return;
      settled = true;
      setBusy(false);
      // It may have failed, or still be on its way. Only the server can tell.
      setShown(null);
    };
    const options: RazorpayOptions = {
      key: page.checkout.key_id,
      order_id: page.checkout.order_id,
      amount: page.order.amount_minor,
      currency: page.order.currency,
      name: page.order.shop_name,
      // A second try inside Checkout would skip our look at the first one.
      retry: { enabled: false },
      modal: { ondismiss: askAgain, confirm_close: true },
      handler: (answer) => {
        settled = true;
        void report(answer);
      },
    };
    try {
      const checkout = new window.Razorpay(options);
      checkout.on("payment.failed", () => {
        askAgain();
        // Another try in the same window would skip our look as well.
        checkout.close?.();
      });
      checkout.open();
    } catch {
      askAgain();
    }
  }

  const facts = shown ? order : null;
  const open = shown?.answer === "open";
  return (
    <main className="pay-page">
      {open ? (
        <Script
          src={CHECKOUT_SCRIPT}
          onReady={() => setScriptReady(true)}
          onError={() => setScriptFailed(true)}
        />
      ) : null}
      <section aria-busy={busy}>
        {facts ? <p className="pay-page__shop">{facts.shop_name}</p> : null}
        <div role="status">
          <h1>{shown?.title ?? "Complete your payment"}</h1>
          <p>
            {shown?.text ??
              "We first check with the payment provider that your order is still open."}
          </p>
          {open && shown?.hint ? <p>{shown.hint}</p> : null}
        </div>
        {facts ? (
          <dl>
            {facts.order_reference ? <div><dt>Order</dt><dd>{facts.order_reference}</dd></div> : null}
            <div><dt>Amount</dt><dd>{formatMoney(facts.amount_minor, facts.currency, 2)}</dd></div>
          </dl>
        ) : null}
        {open && scriptFailed ? (
          <>
            <p>The payment window could not be loaded. An ad blocker or a weak connection can be the reason.</p>
            <button type="button" onClick={() => window.location.reload()}>Reload the page</button>
          </>
        ) : open && facts ? (
          <button type="button" disabled={busy || !scriptReady} onClick={() => void pay()}>
            {scriptReady
              ? `Pay ${formatMoney(facts.amount_minor, facts.currency, 2)}`
              : "Loading the payment window"}
          </button>
        ) : CAN_CHANGE.has(shown?.answer) ? (
          <button type="button" disabled={busy} onClick={() => void check()}>
            {busy ? "Checking" : shown ? "Check again" : "Continue"}
          </button>
        ) : null}
        <small>Test Mode. No real money moves.</small>
      </section>
    </main>
  );
}
