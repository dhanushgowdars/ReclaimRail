import { OperatorDecisionForm } from "@/components/operator-decision-form";
import { type RecoveryPurchase } from "@/lib/recovery-api";
import {
  approvalReason,
  describeChange,
  stopReason,
  withdrawalReason,
} from "@/lib/plain-words";
import { formatMoney, formatTimestamp, titleCase } from "@/lib/presentation";

function headline(purchase: RecoveryPurchase): string {
  if (purchase.possible_double_payment) return "This purchase may have been paid twice";
  if (purchase.status === "paid") {
    return purchase.paid_source === "recovery_link"
      ? "Paid through the recovery link"
      : "Paid by the customer without the recovery link";
  }
  return purchase.stop_reasons.length > 0 ? "Not paid yet, and no new link may be sent" : "Not paid yet";
}

function Attempts({ purchase }: { purchase: RecoveryPurchase }) {
  return (
    <div className="purchase-safety__block">
      <h3>
        Every payment try ({purchase.attempts.length})
        {purchase.order_count > 1 ? ` across ${purchase.order_count} orders` : ""}
      </h3>
      <ol className="purchase-attempts" aria-label="Every payment try">
        {purchase.attempts.map((attempt) => (
          <li key={attempt.provider_payment_id}>
            <div>
              <strong>{attempt.provider_payment_id}</strong>
              <span>
                {formatMoney(attempt.amount_minor, purchase.currency)} by{" "}
                {attempt.payment_method === null ? "unknown method" : titleCase(attempt.payment_method)},{" "}
                {formatTimestamp(attempt.created_at)}
                {purchase.order_count > 1 && attempt.provider_order_id
                  ? `, order ${attempt.provider_order_id}`
                  : ""}
              </span>
              {attempt.failure_reason ? (
                <span>
                  {titleCase(attempt.failure_reason)}
                  {attempt.failure_kind === "uncertain" ? " (may still go through)" : ""}
                </span>
              ) : null}
              {attempt.refunded_minor > 0 ? (
                <span>{formatMoney(attempt.refunded_minor, purchase.currency)} refunded</span>
              ) : null}
            </div>
            <div>
              <b
                className={`badge badge--${attempt.state === "failed" ? "danger" : attempt.state === "captured" ? "success" : "neutral"}`}
              >
                {titleCase(attempt.state)}
              </b>
              {attempt.started_recovery ? <small>Started this recovery</small> : null}
              {attempt.made_on_recovery_link ? <small>Made on the recovery link</small> : null}
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}

function Approvals({ purchase }: { purchase: RecoveryPurchase }) {
  if (purchase.approvals.length === 0) return null;
  return (
    <div className="purchase-safety__block" aria-label="Approval validity" role="group">
      <h3>Approval</h3>
      {purchase.approvals.map((approval) => {
        const waiting = approval.status === "pending" && approval.not_usable_reason === null;
        const title = approval.usable
          ? `Approved, valid until ${formatTimestamp(approval.valid_until)}`
          : waiting
            ? `Waiting for a decision until ${formatTimestamp(approval.valid_until)}`
            : approval.not_usable_reason
              ? "This approval can no longer be used"
              : titleCase(approval.status);
        return (
          <article className="purchase-approval" key={approval.approval_id}>
            <strong>{title}</strong>
            {approval.not_usable_reason ? <p>{approvalReason(approval.not_usable_reason)}</p> : null}
            {approval.decided_by ? (
              <p>
                {approval.decided_by} decided on {formatTimestamp(approval.decided_at)}:{" "}
                {approval.decision_reason}
              </p>
            ) : null}
            {approval.changes.length > 0 ? (
              <details>
                <summary>What changed ({approval.changes.length})</summary>
                <ul>
                  {approval.changes.map((change) => {
                    const words = describeChange(change, purchase.currency);
                    return (
                      <li key={change.fact}>
                        {words.label}: {words.before} → {words.after}
                      </li>
                    );
                  })}
                </ul>
              </details>
            ) : null}
          </article>
        );
      })}
    </div>
  );
}

function UnconfirmedLink({ link }: { link: NonNullable<RecoveryPurchase["unconfirmed_link"]> }) {
  const searches = `${link.empty_searches} search${link.empty_searches === 1 ? "" : "es"} found nothing`;
  return (
    <div className="purchase-safety__block purchase-safety__block--warning" role="group" aria-label="Unconfirmed link">
      <h3>We do not know if a payment link was created</h3>
      <p>
        Razorpay did not answer when we asked for a link. {searches}. That is not proof that no
        link exists, so no second link will be sent.
      </p>
      {link.needs_person ? (
        <OperatorDecisionForm
          url={`/api/recovery/actions/${link.recovery_action_id}/unconfirmed-link`}
          note="Look for the link in the Razorpay Dashboard, then say what you found."
          choices={[
            { label: "Search again", body: { decision: "search_again" } },
            {
              label: "There is no link",
              body: { decision: "confirm_no_link" },
              secondary: true,
              disabled: link.empty_searches < 3,
            },
          ]}
          done="Recorded."
        />
      ) : (
        <p>
          <b>Next search:</b> {link.next_search_at === null ? "soon" : formatTimestamp(link.next_search_at)}
        </p>
      )}
    </div>
  );
}

export function PurchaseSafety({ purchase }: { purchase: RecoveryPurchase }) {
  return (
    <section
      className={`detail-card purchase-safety ${purchase.possible_double_payment ? "purchase-safety--double" : ""}`}
      aria-label="This purchase"
    >
      <p className="kicker">This purchase</p>
      <h2>{headline(purchase)}</h2>
      <p>
        {purchase.reference_type === "merchant" ? "Shop's purchase number" : "Razorpay order"}:{" "}
        <b>{purchase.purchase_reference}</b>
      </p>
      {purchase.possible_double_payment ? (
        <p>
          Payments {purchase.paid_payment_id} and {purchase.extra_payment_id} both succeeded. A person
          should check whether to refund one of them. We count nothing as recovered until then.
        </p>
      ) : null}
      <p>
        {purchase.recovery_attempts_used} of {purchase.recovery_attempts_allowed} recovery attempts used
        for this purchase.
      </p>
      {purchase.link_withdrawal_reason ? (
        <p>
          <b>Link withdrawn:</b> {withdrawalReason(purchase.link_withdrawal_reason)}
        </p>
      ) : null}
      {purchase.unconfirmed_link ? <UnconfirmedLink link={purchase.unconfirmed_link} /> : null}
      {purchase.stop_reasons.length > 0 ? (
        <div className="purchase-safety__block">
          <h3>Why no new link is sent now</h3>
          <ul aria-label="Why no new link is sent now">
            {purchase.stop_reasons.map((code) => (
              <li key={code}>
                {stopReason(code)}
                {code === "uncertain_failure_hold" && purchase.uncertain_failure_until
                  ? ` We keep checking until ${formatTimestamp(purchase.uncertain_failure_until)}, then a person decides.`
                  : ""}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <Attempts purchase={purchase} />
      <Approvals purchase={purchase} />
    </section>
  );
}
