import { OperatorDecisionForm } from "@/components/operator-decision-form";
import { PurchaseOrders } from "@/components/purchase-orders";
import { type RecoveryPurchase } from "@/lib/recovery-api";
import {
  approvalReason,
  describeChange,
  reminderReason,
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
                  {attempt.failure_kind === "uncertain" || attempt.failure_kind === "unknown"
                    ? " (may still go through)"
                    : ""}
                </span>
              ) : null}
              {paymentChecks(attempt) ? <span>{paymentChecks(attempt)}</span> : null}
              {attempt.refunded_minor > 0 ? (
                <span>{formatMoney(attempt.refunded_minor, purchase.currency)} refunded</span>
              ) : null}
              {attempt.refund_started_minor > 0 ? (
                <span>
                  Refund of {formatMoney(attempt.refund_started_minor, purchase.currency)} started,
                  not returned yet
                </span>
              ) : null}
              {attempt.refund_unclear_minor > 0 ? (
                <span>
                  Razorpay&apos;s records disagree about{" "}
                  {formatMoney(attempt.refund_unclear_minor, purchase.currency)} of refunds. A person has
                  to check it.
                </span>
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

function paymentChecks(attempt: RecoveryPurchase["attempts"][number]): string | null {
  const next = attempt.next_check_at === null ? "soon" : formatTimestamp(attempt.next_check_at);
  switch (attempt.checks) {
    case "active":
      return `Asked Razorpay ${formatTimestamp(attempt.last_checked_at)}, next time ${next}`;
    case "retrying":
      return `Razorpay did not answer. Next try ${next}`;
    case "finished":
      return "Checks are finished. A new message from Razorpay starts them again";
    case "not_stored":
      return `Razorpay answers, but its answer does not fit our records. A person has to compare this order in Razorpay. ${attempt.next_check_at === null ? "We do not ask again by ourselves" : `Next try ${next}`}`;
    case "undecided":
      return "Checks ended without a clear answer. Look at this payment in Razorpay";
    default:
      return null;
  }
}

function Reminder({ contact }: { contact: RecoveryPurchase["contact"] }) {
  const { reminder } = contact;
  if (reminder === null) return null;
  const when = formatTimestamp(reminder.due_at);
  if (reminder.status === "sent") {
    return (
      <p>
        <b>Reminder:</b> sent on {formatTimestamp(reminder.sent_at)}. No more messages will follow.
      </p>
    );
  }
  if (reminder.status === "skipped") {
    return (
      <p>
        <b>No reminder:</b> {reason(reminder.reason)}
      </p>
    );
  }
  return (
    <p>
      <b>Reminder:</b>{" "}
      {reminder.reason === null
        ? `planned for ${when}, for the same link. We check everything again just before.`
        : `waiting. ${reason(reminder.reason)} We look again on ${when}.`}
    </p>
  );
}

const reason = (code: string | null) => (code === null ? "" : reminderReason(code));

const channelName = (channel: string | null) =>
  channel === "sms" ? "SMS" : channel === "email" ? "email" : "all messages";

function Contact({ purchase, recoveryCaseId }: { purchase: RecoveryPurchase; recoveryCaseId: string }) {
  const { contact } = purchase;
  const stopped = contact.answers[0]?.decision === "withdrawn";
  const canAgree = !contact.payment_lab && !contact.allowed && purchase.status !== "paid";
  return (
    <div className="purchase-safety__block" role="group" aria-label="Contact with the customer">
      <h3>
        Contact with the customer{" "}
        <b className={`badge badge--${contact.allowed ? "success" : "neutral"}`}>
          {contact.allowed ? "Allowed" : stopped ? "Customer said stop" : "Not allowed"}
        </b>
      </h3>
      {contact.waiting_for_permission_until !== null ? (
        <p>
          The shop has not told us that this customer agreed to be contacted, so no link is made.
          Recovery ends on {formatTimestamp(contact.waiting_for_permission_until)} if nobody records an
          agreement.
        </p>
      ) : null}
      <p>
        {contact.messages_sent} of {contact.messages_allowed} messages sent for this purchase.
      </p>
      <Reminder contact={contact} />
      {contact.answers.length > 0 ? (
        <details>
          <summary>What was recorded ({contact.answers.length})</summary>
          <ul aria-label="Recorded answers">
            {contact.answers.map((answer) => (
              <li key={`${answer.recorded_at}-${answer.channel}-${answer.decision}`}>
                {answer.decision === "granted" ? "Agreed to" : "Stop for"} {channelName(answer.channel)},{" "}
                {formatTimestamp(answer.recorded_at)}.{" "}
                {answer.source === "shop_order"
                  ? `The shop wrote it in ${answer.evidence}.`
                  : `${answer.recorded_by}: ${answer.evidence}`}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      {!stopped || canAgree ? (
        <details>
          <summary>Record what the customer said</summary>
          <OperatorDecisionForm
            url={`/api/recovery/cases/${recoveryCaseId}/contact-permission`}
            note="A stop works at once. If we already sent this person a message, it also covers their other purchases."
            choices={[
              ...(stopped
                ? []
                : [{ label: "Customer said stop", body: { decision: "withdrawn" }, secondary: true }]),
              ...(canAgree
                ? [
                    {
                      label: "Agreed to SMS",
                      body: { decision: "granted", channel: "sms" },
                    },
                    {
                      label: "Agreed to email",
                      body: { decision: "granted", channel: "email" },
                    },
                  ]
                : []),
            ]}
            done="Recorded."
          />
        </details>
      ) : null}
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

export function PurchaseSafety({
  purchase,
  recoveryCaseId,
}: {
  purchase: RecoveryPurchase;
  recoveryCaseId: string;
}) {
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
      {purchase.link_retry ? (
        <div className="purchase-safety__block purchase-safety__block--warning" role="group" aria-label="Link delayed">
          <h3>{purchase.link_retry.needs_person ? "Razorpay stayed too busy" : "The payment link is delayed"}</h3>
          <p>
            Razorpay refused {purchase.link_retry.refusals}{" "}
            {purchase.link_retry.refusals === 1 ? "request" : "requests"} for this link because of too many
            requests. No link was made.{" "}
            {purchase.link_retry.next_try_at === null
              ? "We stopped trying. A person should decide what to do."
              : `We check the payment again and retry at ${formatTimestamp(purchase.link_retry.next_try_at)}.`}
          </p>
        </div>
      ) : null}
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
                {code === "new_order_started" && purchase.new_order_until
                  ? ` We wait until ${formatTimestamp(purchase.new_order_until)}.`
                  : ""}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <PurchaseOrders purchase={purchase} />
      <Contact purchase={purchase} recoveryCaseId={recoveryCaseId} />
      <Attempts purchase={purchase} />
      <Approvals purchase={purchase} />
    </section>
  );
}
