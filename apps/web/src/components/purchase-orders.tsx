import { OperatorDecisionForm } from "@/components/operator-decision-form";
import { type RecoveryPurchase } from "@/lib/recovery-api";
import { checkProblem, registrationReason } from "@/lib/plain-words";
import { formatTimestamp } from "@/lib/presentation";

type RegisteredOrder = RecoveryPurchase["registered_orders"][number];

function badge(order: RegisteredOrder): { text: string; tone: string } {
  if (order.needs_person) return { text: "Needs a person", tone: "warning" };
  if (order.status === "refused") return { text: "Not accepted", tone: "danger" };
  if (order.open) return { text: "Being checked", tone: "warning" };
  return { text: "Confirmed by Razorpay", tone: "success" };
}

function paymentsLine(order: RegisteredOrder): string {
  if (order.payment_known) return "Its payment tries are in the list below";
  if (order.payments_checked_at !== null) {
    const next = order.next_check_at === null ? "" : `, next time ${formatTimestamp(order.next_check_at)}`;
    return `No payment try when we asked Razorpay on ${formatTimestamp(order.payments_checked_at)}${next}`;
  }
  return "We do not know yet whether somebody paid on it";
}

function Decision({ order }: { order: RegisteredOrder }) {
  const reason = order.review_reason;
  return (
    <details>
      <summary>Decide about {order.provider_order_id}</summary>
      <OperatorDecisionForm
        url={`/api/recovery/order-registrations/${order.registration_id}/decision`}
        note="Ask the shop first. No decision here marks anything as paid."
        choices={[
          { label: "Check again", body: { decision: "check_again" } },
          ...(reason === "purchase_amount_differs"
            ? [{ label: "Same purchase", body: { decision: "same_purchase" }, secondary: true }]
            : []),
          {
            label: reason === "reported_differently" ? "Keep the first report" : "Ignore this report",
            body: { decision: "dismiss" },
            secondary: true,
          },
        ]}
        done="Recorded."
      />
    </details>
  );
}

/** Which orders we know, who told us, and what nobody can know. */
export function PurchaseOrders({ purchase }: { purchase: RecoveryPurchase }) {
  const orders = purchase.registered_orders;
  const others = purchase.unregistered_order_count;
  const registered =
    orders.length === 0
      ? "The shop has not registered an order of this purchase with us."
      : `The shop registered ${orders.length} ${orders.length === 1 ? "order" : "orders"} of this purchase.`;
  return (
    <div className="purchase-safety__block" role="group" aria-label="Orders we know">
      <h3>Orders we know</h3>
      <p>
        {registered}
        {others > 0
          ? ` ${others} ${others === 1 ? "order is" : "orders are"} known only from a payment try.`
          : ""}{" "}
        If the shop opened another order and did not tell us, we cannot see a payment on it.
      </p>
      {orders.length > 0 ? (
        <ol className="purchase-attempts" aria-label="Registered orders">
          {orders.map((order) => {
            const state = badge(order);
            return (
              <li key={order.registration_id}>
                <div>
                  <strong>{order.provider_order_id}</strong>
                  <span>Registered {formatTimestamp(order.registered_at)}</span>
                  {order.review_reason ? <span>{registrationReason(order.review_reason)}</span> : null}
                  {order.check_problem && order.status !== "refused" ? <span>{checkProblem(order.check_problem)}</span> : null}
                  {order.status === "refused" ? null : <span>{paymentsLine(order)}</span>}
                  {order.needs_person ? <Decision order={order} /> : null}
                </div>
                <div>
                  <b className={`badge badge--${state.tone}`}>{state.text}</b>
                </div>
              </li>
            );
          })}
        </ol>
      ) : null}
    </div>
  );
}
