import { type FactChange } from "@/lib/recovery-api";
import { formatMoney, titleCase } from "@/lib/presentation";

/** One sentence for every fixed reason the rules can give for not sending a link. */
const STOP_REASONS: Record<string, string> = {
  payment_already_completed: "This payment has already gone through.",
  purchase_already_paid: "The customer has already paid for this purchase.",
  late_authorization_detected: "The original payment went through late.",
  purchase_ended: "The shop cancelled this purchase, or it expired.",
  purchase_amount_changed: "The shop said that this purchase costs something else now.",
  customer_named_a_day: "The customer named a day for paying. We wait for it.",
  another_agent_collects: "Another agent of the shop may be collecting right now. We wait.",
  case_terminal: "This recovery is finished.",
  case_already_escalated: "This recovery is waiting for a person.",
  max_attempts_reached: "This purchase has used all its recovery attempts.",
  quiet_period_active: "The customer was contacted recently. We wait before trying again.",
  incident_circuit_breaker: "Many payments are failing right now, so new links are paused.",
  emergency_stop_global: "All recovery is stopped by an emergency stop.",
  emergency_stop_account: "Recovery for this account is stopped by an emergency stop.",
  uncertain_failure_hold: "Razorpay's failure is not final yet. The payment may still go through.",
  purchase_join_pending: "Two orders of this purchase are being joined.",
  duplicate_payment_link: "This purchase already has a payment link.",
  pay_address_live: "The customer still has an open page to pay for this order.",
  contact_consent_missing: "The customer has not agreed to be contacted.",
  contact_limit_reached: "This customer already got the two messages we allow for a purchase.",
  dispute_reported: "The customer's bank reported a dispute. A person has to look at it.",
  customer_asked_to_stop: "The customer asked us to stop.",
  order_registration_open:
    "The shop told us about an order that is not settled yet. It may already be paid, so we wait.",
  new_order_started: "The customer has just been given a new order and may be paying on it.",
  customer_message_open: "The customer wrote to the shop. A person has to read it first.",
  amount_mismatch: "The amount does not match the purchase.",
  currency_mismatch: "The currency does not match the purchase.",
  automatic_amount_limit: "The amount is too high to send without a person.",
};

const APPROVAL_REASONS: Record<string, string> = {
  facts_changed: "Something changed after this was shown for approval.",
  facts_not_recorded: "The facts behind this approval were not recorded.",
  approval_expired: "The approval ran out of time.",
  policy_refused: "The safety rules no longer allow it. A person cannot override them.",
  purchase_paid: "The customer has already paid.",
  payment_evidence_changed: "New information about the payment arrived.",
};

/** Why a reminder is waiting or was not sent. */
const REMINDER_REASONS: Record<string, string> = {
  not_due: "It is too soon after the first message.",
  outside_contact_hours: "We only send between 9 in the morning and 9 in the evening.",
  case_busy: "Another step of this recovery is still running.",
  waiting_for_person: "This recovery is waiting for a person.",
  payment_being_checked: "A payment for this purchase may be going through. We check it first.",
  razorpay_unavailable: "Razorpay did not answer, so we could not check that it is still unpaid.",
  purchase_paid: "The customer has already paid.",
  case_closed: "This recovery is finished.",
  purchase_ended: "The shop cancelled this purchase, or it expired.",
  link_not_active: "The link the customer got no longer works.",
  link_ends_soon: "The link ends too soon to be useful.",
  no_contact_details: "Razorpay has no phone number or email for this customer.",
  permission_missing: "The customer has not agreed to be contacted.",
  permission_withdrawn: "The customer asked us to stop.",
  permission_cannot_be_checked: "We could not check whether this customer asked us to stop.",
  contact_limit_reached: "The customer already got the two messages we allow.",
  dispute_reported: "The customer's bank reported a dispute.",
  unclear_payment_failure: "A payment failed and the reason is unclear, so we do not ask again.",
  rules_refused: "A safety rule does not allow it right now.",
  message_not_accepted: "Razorpay did not accept the message. We do not try again.",
  delivery_unknown: "It may have arrived, so we do not send it again.",
};

/** Why a person has to look at an order that the shop registered. */
const REGISTRATION_REASONS: Record<string, string> = {
  account_not_proven: "We cannot confirm yet that this order belongs to this shop.",
  reported_differently: "The shop reported this order twice, with different details. We kept the first report.",
  order_not_found: "Razorpay does not know this order.",
  order_amount_differs: "Razorpay has another amount or currency for this order.",
  purchase_number_differs: "The order at Razorpay names another purchase.",
  purchase_amount_differs: "This order has another amount than the purchase.",
  purchase_currency_differs: "This order has another currency than the purchase.",
  belongs_to_another_purchase: "This order already belongs to another purchase.",
  made_up_order: "The payments on this order are made up for a drill, so we do not ask Razorpay about it.",
  checks_ended: "We asked Razorpay for a week and got no clear answer.",
};

const CHECK_PROBLEMS: Record<string, string> = {
  razorpay_unavailable: "Razorpay did not answer the last time",
  order_not_found: "Razorpay did not find it the last time",
  answer_invalid: "Razorpay's last answer could not be used",
  paid_without_payment: "Razorpay calls the order paid, but shows no payment. We do not count it as paid",
  payment_not_stored: "A payment on it does not fit what we have stored",
};

const WITHDRAWAL_REASONS: Record<string, string> = {
  purchase_joined_another: "Another order of the same purchase already has a recovery.",
};

export const stopReason = (code: string) => STOP_REASONS[code] ?? titleCase(code);
export const registrationReason = (code: string) => REGISTRATION_REASONS[code] ?? titleCase(code);
export const checkProblem = (code: string) => CHECK_PROBLEMS[code] ?? titleCase(code);
export const reminderReason = (code: string) => REMINDER_REASONS[code] ?? titleCase(code);
export const approvalReason = (code: string) => APPROVAL_REASONS[code] ?? titleCase(code);
export const withdrawalReason = (code: string) => WITHDRAWAL_REASONS[code] ?? titleCase(code);

const FACT_LABELS: Record<string, string> = {
  "action.amount_minor": "Link amount",
  "case.amount_minor": "Purchase amount",
  "case.contact_consent": "Customer agreed to contact",
  "case.active_payment_link": "Open payment link",
  "case.late_success_detected": "Original payment went through late",
  "case.incident_severity": "Payment incident",
  "purchase.status": "Purchase",
  "purchase.possible_double_payment": "Possible double payment",
  "purchase.recovery_attempts": "Recovery attempts used",
};

const PAYMENT_FACT_LABELS: Record<string, string> = {
  state: "status",
  refunded_minor: "refunded amount",
  truth: "checked status",
  truth_version: "evidence version",
  evidence_sha256: "evidence",
};

function factValue(fact: string, value: unknown, currency: string): string {
  if (value === null || value === undefined) return "none";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "number" && fact.endsWith("_minor")) return formatMoney(value, currency);
  const text = String(value);
  return text.length > 40 ? `${text.slice(0, 10)}…` : titleCase(text);
}

export function describeChange(
  { fact, before, after }: FactChange,
  currency: string,
): { label: string; before: string; after: string } {
  const payment = /^payment\.(.+)\.([a-z0-9_]+)$/u.exec(fact);
  const order = /^order\.(.+)\.registration$/u.exec(fact);
  const label = order
    ? `Order ${order[1]} registered by the shop`
    : payment
    ? `Payment ${payment[1]}: ${PAYMENT_FACT_LABELS[payment[2]] ?? titleCase(payment[2])}`
    : (FACT_LABELS[fact] ?? titleCase(fact.replaceAll(".", " ")));
  return {
    label,
    before: factValue(fact, before, currency),
    after: factValue(fact, after, currency),
  };
}
