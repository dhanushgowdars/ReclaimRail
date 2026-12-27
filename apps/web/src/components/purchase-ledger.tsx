import { ArrowUpRight } from "lucide-react";
import Link from "next/link";

import {
  type LedgerEntry,
  type LedgerPurchase,
  type RecoveryDashboardSummary,
} from "@/lib/recovery-api";
import { formatMoney, formatTimestamp } from "@/lib/presentation";

function totals(summary: RecoveryDashboardSummary): Array<{
  entry: LedgerEntry;
  label: string;
  amount: number;
  count: number;
  note: string;
}> {
  return [
    {
      entry: "recovered",
      label: "Recovered",
      amount: summary.verified_recovered_minor,
      count: summary.recovered_case_count,
      note: "Paid through our link and confirmed by Razorpay, minus refunds",
    },
    ...(summary.paid_while_address_open_count > 0
      ? [{
          entry: "paid_while_address_open" as const,
          label: "Paid while address open",
          amount: summary.paid_while_address_open_minor,
          count: summary.paid_while_address_open_count,
          note: "Paid on the original order while our address was open. Our page did not report it, so it is not recovered through us",
        }]
      : []),
    {
      entry: "at_risk",
      label: "Still unpaid",
      amount: summary.revenue_at_risk_minor,
      count: summary.active_case_count,
      note: "Recovery is still open. This is not revenue",
    },
    {
      entry: "link_withdrawn",
      label: "Link withdrawn",
      amount: summary.duplicate_collection_prevented_minor,
      count: summary.link_withdrawn_count,
      note: "The customer paid another way, so we took the link back. We recovered nothing here",
    },
    {
      entry: "possible_double_payment",
      label: "Possible double payment",
      amount: summary.possible_double_payment_minor,
      count: summary.possible_double_payment_count,
      note: "Two payments succeeded. A person should check. Not counted as recovered",
    },
  ];
}

export function PurchaseLedger({
  summary,
  entry,
  purchases,
}: {
  summary: RecoveryDashboardSummary;
  entry: LedgerEntry;
  purchases: LedgerPurchase[];
}) {
  const all = totals(summary);
  const open = all.find((total) => total.entry === entry) ?? all[0];
  return (
    <section className="purchase-ledger" aria-label="Totals by purchase">
      <p className="purchase-ledger__intro">Each purchase is counted once. Open a total to see its purchases.</p>
      <nav className="purchase-ledger__totals" aria-label="Totals">
        {all.map((total) => (
          <Link
            key={total.entry}
            href={`/outcomes?entry=${total.entry}`}
            scroll={false}
            aria-current={total.entry === entry ? "true" : undefined}
            className={`purchase-ledger__total purchase-ledger__total--${total.entry}`}
          >
            <span>{total.label}</span>
            <strong>{formatMoney(total.amount, summary.currency)}</strong>
            <small>
              {total.count} purchase{total.count === 1 ? "" : "s"}. {total.note}
            </small>
          </Link>
        ))}
      </nav>
      <h3>
        {open.label}: {purchases.length} purchase{purchases.length === 1 ? "" : "s"}
      </h3>
      {purchases.length === 0 ? (
        <p className="detail-empty">No purchases here.</p>
      ) : (
        <ul className="purchase-ledger__list" aria-label={`${open.label} purchases`}>
          {purchases.map((purchase) => {
            const row = (
              <>
                <span>
                  <strong>{purchase.purchase_reference ?? purchase.purchase_id}</strong>
                  <small>
                    {formatTimestamp(purchase.occurred_at)}
                    {entry === "possible_double_payment"
                      ? ` · ${purchase.paid_payment_id} and ${purchase.extra_payment_id}`
                      : ""}
                  </small>
                </span>
                <b>{formatMoney(purchase.amount_minor, summary.currency)}</b>
              </>
            );
            return (
              <li key={purchase.purchase_id}>
                {purchase.recovery_case_id === null ? (
                  <div>{row}</div>
                ) : (
                  <Link href={`/cases/${purchase.recovery_case_id}`}>
                    {row}
                    <ArrowUpRight size={16} aria-hidden="true" />
                  </Link>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
