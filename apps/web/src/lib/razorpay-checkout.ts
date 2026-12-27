/** Razorpay's own page for paying. Both pages that open it share this description. */
export const CHECKOUT_SCRIPT = "https://checkout.razorpay.com/v1/checkout.js";

/** Sent to the browser after a payment. A hint for the server, never a proof of money. */
export type CheckoutAnswer = {
  razorpay_payment_id: string;
  razorpay_order_id: string;
  razorpay_signature: string;
};

export type RazorpayOptions = {
  key: string;
  amount: number;
  currency: string;
  name: string;
  description?: string;
  order_id: string;
  timeout?: number;
  theme?: { color: string };
  retry: { enabled: boolean };
  prefill?: { email: string };
  modal: { ondismiss: () => void; confirm_close: boolean };
  handler: (answer: CheckoutAnswer) => void;
};

export type RazorpayInstance = {
  open: () => void;
  close?: () => void;
  on: (event: "payment.failed", handler: () => void) => void;
};

declare global {
  interface Window {
    Razorpay?: new (options: RazorpayOptions) => RazorpayInstance;
  }
}
