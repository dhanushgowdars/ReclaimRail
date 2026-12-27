"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { ArrowUpRight, CheckCircle2, Clock3, Search } from "lucide-react";

import { type LedgerPurchase, type RecoveryOutcome } from "@/lib/recovery-api";
import { formatMoney, formatTimestamp, titleCase } from "@/lib/presentation";

type EvidenceState = "all" | "recovered" | "pending" | "protected" | "while_open" | "double" | "closed";
const LEDGER_PAGE_SIZE = 10;

/** A paid link counts only while its purchase is in the recovered total. */
function stateOf(outcome: RecoveryOutcome, counted: ReadonlySet<string | null>, whileOpen: ReadonlySet<string | null>): Exclude<EvidenceState, "all"> {
  const netRecovered = outcome.gross_recovered_minor - outcome.reversed_minor;
  if (
    outcome.status === "duplicate_collection_prevented" ||
    outcome.duplicate_collection_prevented_minor > 0
  ) {
    return "protected";
  }
  if (netRecovered > 0) {
    if (counted.has(outcome.recovery_case_id)) return "recovered";
    return whileOpen.has(outcome.recovery_case_id) ? "while_open" : "double";
  }
  return outcome.status === "payment_link_pending" ? "pending" : "closed";
}

function stateCopy(state: Exclude<EvidenceState, "all">, status: string) {
  if (state === "recovered") {
    return {
      label: "Recovered",
      detail: "Razorpay confirmed that the recovery payment was paid",
      background: "#e8f8f1",
      color: "#087a55",
      border: "#9ee5c8",
    };
  }
  if (state === "protected") {
    return {
      label: "Link withdrawn",
      detail: "The customer paid another way, so the link was taken back",
      background: "#fff3df",
      color: "#a85300",
      border: "#f7cf91",
    };
  }
  if (state === "while_open") {
    return {
      label: "Paid while our address was open",
      detail: "Paid on the original order. Our page did not report it, so it is not counted as recovered",
      background: "#eef4ff",
      color: "#235ea8",
      border: "#b8d4ff",
    };
  }
  if (state === "double") {
    return {
      label: "Possible double payment",
      detail: "Two payments succeeded. Nothing is counted until a person has checked",
      background: "#fff1ef",
      color: "#a52a1a",
      border: "#f2b8ae",
    };
  }
  if (state === "closed") {
    return {
      label: titleCase(status),
      detail: status === "reversed" ? "The recovered payment was refunded in full" : "The link closed without a payment",
      background: "#f3f5f8",
      color: "#4a5d73",
      border: "#d3dce6",
    };
  }
  return {
    label: "Payment pending",
    detail: "Payment link created; Razorpay has not confirmed payment",
    background: "#eef4ff",
    color: "#235ea8",
    border: "#b8d4ff",
  };
}

export function OutcomeLedger({ outcomes, recoveredPurchases, paidWhileOpen, currency }: { outcomes: RecoveryOutcome[]; recoveredPurchases: LedgerPurchase[]; paidWhileOpen: LedgerPurchase[]; currency: string }) {
  const [stateFilter, setStateFilter] = useState<EvidenceState>("all");
  const [query, setQuery] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [visibleCount, setVisibleCount] = useState(LEDGER_PAGE_SIZE);

  const counted = useMemo(
    () => new Set(recoveredPurchases.map((purchase) => purchase.recovery_case_id)),
    [recoveredPurchases],
  );
  const whileOpen = useMemo(
    () => new Set(paidWhileOpen.map((purchase) => purchase.recovery_case_id)),
    [paidWhileOpen],
  );
  const recovered = useMemo(
    () => outcomes.filter((outcome) => stateOf(outcome, counted, whileOpen) === "recovered"),
    [outcomes, counted, whileOpen],
  );
  const pending = useMemo(
    () => outcomes.filter((outcome) => stateOf(outcome, counted, whileOpen) === "pending"),
    [outcomes, counted, whileOpen],
  );
  const protectedOutcomes = useMemo(
    () => outcomes.filter((outcome) => stateOf(outcome, counted, whileOpen) === "protected"),
    [outcomes, counted, whileOpen],
  );

  const double = outcomes.filter((outcome) => stateOf(outcome, counted, whileOpen) === "double");
  const closed = useMemo(
    () => outcomes.filter((outcome) => stateOf(outcome, counted, whileOpen) === "closed"),
    [outcomes, counted, whileOpen],
  );

  const pendingValue = pending.reduce(
    (total, outcome) => total + Math.max(0, outcome.original_amount_minor),
    0,
  );
  const conversionBase = outcomes.length;
  const conversion = conversionBase === 0
    ? null
    : (recovered.length / conversionBase) * 100;

  const dailyRecovery = recoveredPurchases.reduce<Record<string, { amount: number; cases: number; label: string }>>(
    (result, purchase) => {
      const date = new Date(purchase.occurred_at);
      const key = date.toISOString().slice(0, 10);
      const current = result[key] ?? {
        amount: 0,
        cases: 0,
        label: date.toLocaleDateString("en-IN", { day: "numeric", month: "short" }),
      };
      result[key] = {
        ...current,
        amount: current.amount + purchase.amount_minor,
        cases: current.cases + 1,
      };
      return result;
    },
    {},
  );
  const bars = Object.entries(dailyRecovery).sort(([first], [second]) => first.localeCompare(second)).slice(-6);
  const largestBar = Math.max(...bars.map(([, value]) => value.amount), 1);

  const filtered = outcomes.filter((outcome) => {
    const matchesState = stateFilter === "all" || stateOf(outcome, counted, whileOpen) === stateFilter;
    const occurredOn = outcome.occurred_at.slice(0, 10);
    const matchesDate = (!dateFrom || occurredOn >= dateFrom) && (!dateTo || occurredOn <= dateTo);
    const haystack = [
      outcome.recovery_case_id,
      outcome.status,
      outcome.payment_link_id ?? "",
    ].join(" ").toLowerCase();
    return matchesState && matchesDate && haystack.includes(query.trim().toLowerCase());
  });
  const shown = filtered.slice(0, visibleCount);

  const metrics = [
    {
      label: "Pending recovery value",
      value: formatMoney(pendingValue, currency),
      note: `${pending.length} payment link${pending.length === 1 ? "" : "s"} awaiting payment - not revenue`,
      icon: Clock3,
      color: "#9a5d00",
      background: "#fffaf0",
      border: "#f8d9a0",
    },
    {
      label: "Provider-confirmed recovery rate",
      value: conversion === null ? "—" : `${conversion.toFixed(1)}%`,
      note: conversionBase === 0 ? "No recovery outcomes yet" : `${recovered.length} of ${conversionBase} recovery outcomes are provider-confirmed`,
      icon: CheckCircle2,
      color: "#1d5eb6",
      background: "#f4f8ff",
      border: "#bfd7ff",
    },
  ];

  return (
    <div className="outcome-ledger" style={{ width: "100%", maxWidth: "none" }}>
      <section
        aria-label="Recovery outcome summary"
        style={{
          display: "grid",
          gridTemplateColumns: `repeat(${metrics.length}, minmax(0, 1fr))`,
          width: "100%",
          gap: 14,
          marginBottom: 22,
        }}
      >
        {metrics.map((metric) => {
          const Icon = metric.icon;
          return (
            <article
              key={metric.label}
              style={{
                minHeight: 150,
                padding: 20,
                border: `1px solid ${metric.border}`,
                borderRadius: 14,
                background: metric.background,
                display: "grid",
                alignContent: "space-between",
              }}
            >
              <Icon size={22} color={metric.color} strokeWidth={2.2} />
              <div>
                <p style={{ margin: "10px 0 6px", color: "#48627d", fontSize: 14, fontWeight: 750 }}>{metric.label}</p>
                <strong style={{ color: "#082f5c", fontSize: 29, letterSpacing: "-0.035em" }}>{metric.value}</strong>
                <p style={{ margin: "8px 0 0", color: "#526b85", fontSize: 13, lineHeight: 1.35, fontWeight: 650 }}>{metric.note}</p>
              </div>
            </article>
          );
        })}
      </section>

      <section
        aria-label="Verified recovered amount by date"
        style={{ width: "100%", padding: 22, border: "1px solid #d8e5f4", borderRadius: 14, background: "#fff", marginBottom: 20 }}
      >
        <div style={{ display: "flex", alignItems: "start", justifyContent: "space-between", gap: 16, marginBottom: 18 }}>
          <div>
            <p className="kicker">Recovered revenue</p>
            <h3 style={{ margin: "0 0 7px", fontSize: 23 }}>Verified recovered amount by date</h3>
            <p style={{ margin: 0, color: "#53708c", fontSize: 14, fontWeight: 600 }}>Only recovery payments confirmed as paid by Razorpay are included.</p>
          </div>
          <span style={{ padding: "7px 10px", borderRadius: 99, background: "#eef5ff", color: "#275fa8", fontSize: 12, fontWeight: 800, whiteSpace: "nowrap" }}>
            {bars.length} recovery date{bars.length === 1 ? "" : "s"}
          </span>
        </div>

        <p style={{ margin: "0 0 9px", color: "#405e7d", fontSize: 13, fontWeight: 800 }}>Recovered amount (INR)</p>
        <div style={{ minHeight: 224, padding: "14px 18px 0", borderLeft: "1px solid #d8e5f4", borderBottom: "1px solid #d8e5f4", background: "repeating-linear-gradient(to top, transparent 0, transparent 53px, #edf3fa 54px)" }}>
          {bars.length === 0 ? (
            <p style={{ color: "#5f7287", fontSize: 14 }}>No recovery payments have been confirmed as paid yet.</p>
          ) : (
            <div
              style={{
                display: "grid",
                gridTemplateColumns: `repeat(${bars.length}, minmax(118px, 150px))`,
                justifyContent: "start",
                alignItems: "end",
                gap: 22,
                height: 206,
              }}
            >
              {bars.map(([date, value]) => (
                <div key={date} title={`${value.label}: ${formatMoney(value.amount, currency)} across ${value.cases} purchase${value.cases === 1 ? "" : "s"}`} style={{ display: "grid", gridTemplateRows: "auto 1fr auto", alignItems: "end", height: "100%" }}>
                  <strong style={{ display: "block", marginBottom: 8, color: "#082f5c", fontSize: 15, textAlign: "left" }}>{formatMoney(value.amount, currency)}</strong>
                  <div style={{ height: "100%", display: "flex", alignItems: "end" }}>
                    <i style={{ display: "block", width: "100%", height: `${Math.max(16, (value.amount / largestBar) * 100)}%`, borderRadius: "7px 7px 1px 1px", background: "#2563eb" }} />
                  </div>
                  <span style={{ display: "block", paddingTop: 9, color: "#5d738c", fontSize: 13, fontWeight: 700, textAlign: "left" }}>{value.label}</span>
                </div>
              ))}
            </div>
          )}
        </div>
        <p style={{ margin: "9px 0 0", color: "#5d738c", fontSize: 13, fontWeight: 700 }}>Recovery date</p>
      </section>

      <section aria-label="Outcome evidence">
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: 14, marginBottom: 16 }}>
          <div className="outcome-ledger__filters" style={{ margin: 0 }}>
            {([
              ["all", `All evidence (${outcomes.length})`],
              ["recovered", `Recovered (${recovered.length})`],
              ["pending", `Pending (${pending.length})`],
              ["protected", `Link withdrawn (${protectedOutcomes.length})`],
              ...(paidWhileOpen.length > 0 ? [["while_open", `Paid while address open (${paidWhileOpen.length})`] as const] : []),
              ["double", `Possible double payment (${double.length})`],
              ["closed", `Closed (${closed.length})`],
            ] as const).map(([value, label]) => (
              <button className={stateFilter === value ? "is-active" : ""} key={value} onClick={() => { setStateFilter(value); setVisibleCount(LEDGER_PAGE_SIZE); }}>{label}</button>
            ))}
          </div>
          <label style={{ position: "relative", display: "block", minWidth: 290 }}>
            <Search size={17} style={{ position: "absolute", left: 12, top: 12, color: "#627991" }} />
            <input
              aria-label="Search cases"
              value={query}
              onChange={(event) => { setQuery(event.target.value); setVisibleCount(LEDGER_PAGE_SIZE); }}
              placeholder="Search case ID or outcome"
              style={{ width: "100%", minHeight: 42, padding: "0 12px 0 37px", border: "1px solid #c9d9ea", borderRadius: 9, background: "#fff", color: "#102f50", fontSize: 14, outline: "none" }}
            />
          </label>
          <label style={{ color: "#526b85", fontSize: 12, fontWeight: 750 }}>From <input aria-label="Outcomes from date" type="date" value={dateFrom} onChange={(event) => { setDateFrom(event.target.value); setVisibleCount(LEDGER_PAGE_SIZE); }} style={{ minHeight: 42, marginLeft: 5, padding: "0 8px", border: "1px solid #c9d9ea", borderRadius: 9 }} /></label>
          <label style={{ color: "#526b85", fontSize: 12, fontWeight: 750 }}>To <input aria-label="Outcomes to date" type="date" value={dateTo} onChange={(event) => { setDateTo(event.target.value); setVisibleCount(LEDGER_PAGE_SIZE); }} style={{ minHeight: 42, marginLeft: 5, padding: "0 8px", border: "1px solid #c9d9ea", borderRadius: 9 }} /></label>
        </div>

        <div style={{ display: "flex", alignItems: "end", justifyContent: "space-between", marginBottom: 10 }}>
          <div>
            <p className="kicker">Recovery proof</p>
            <h3 style={{ margin: 0, fontSize: 22 }}>{stateFilter === "all" ? "All recovery outcomes" : stateFilter === "recovered" ? "Recovered payments" : stateFilter === "pending" ? "Payment links awaiting payment" : stateFilter === "protected" ? "Links withdrawn" : stateFilter === "while_open" ? "Paid while our address was open" : stateFilter === "double" ? "Possible double payments" : "Links closed without payment"}</h3>
          </div>
          <span style={{ color: "#52708c", fontSize: 13, fontWeight: 800 }}>Showing {shown.length} of {filtered.length} matching · {outcomes.length} stored</span>
        </div>

        <div style={{ overflowX: "auto", border: "1px solid #d8e5f4", borderRadius: 12, background: "#fff" }}>
          <div style={{ minWidth: 940, display: "grid", gridTemplateColumns: "1.35fr 1.1fr 1.45fr 1fr 1fr 1.1fr", gap: 16, padding: "13px 18px", borderBottom: "1px solid #d8e5f4", color: "#58718c", fontSize: 12, fontWeight: 850, textTransform: "uppercase", letterSpacing: ".055em" }}>
            <span>Case / original amount</span><span>Recorded action</span><span>Payment outcome</span><span>Recovered at</span><span>Value</span><span>Evidence</span>
          </div>
          {shown.length === 0 ? (
            <p style={{ padding: 20, margin: 0, color: "#5f7287" }}>No cases match this evidence view.</p>
          ) : shown.map((outcome) => {
            const state = stateOf(outcome, counted, whileOpen);
            const presentation = stateCopy(state, outcome.status);
            const value = state === "recovered"
              ? Math.max(0, outcome.gross_recovered_minor - outcome.reversed_minor)
              : state === "protected"
                ? Math.max(0, outcome.duplicate_collection_prevented_minor)
                : Math.max(0, outcome.original_amount_minor);
            const recordedAction = state === "recovered" || state === "while_open" || state === "double"
              ? "Payment link paid"
              : state === "pending"
                ? "Payment link created"
                : outcome.payment_link_id
                  ? state === "protected" ? "Payment link withdrawn" : "Payment link closed"
                  : "No payment link executed";
            return (
              <Link
                href={`/cases/${outcome.recovery_case_id}`}
                key={outcome.recovery_outcome_id}
                style={{ minWidth: 940, display: "grid", gridTemplateColumns: "1.35fr 1.1fr 1.45fr 1fr 1fr 1.1fr", alignItems: "center", gap: 16, padding: "16px 18px", borderBottom: "1px solid #e4edf7", color: "inherit", textDecoration: "none" }}
              >
                <span><strong style={{ display: "block", color: "#082f5c", fontSize: 14 }}>CASE-{outcome.recovery_case_id.slice(-8).toUpperCase()}</strong><small style={{ display: "block", marginTop: 5, color: "#5d738c", fontSize: 13 }}>{formatMoney(outcome.original_amount_minor, outcome.currency)} original payment</small></span>
                <span style={{ color: "#314f6c", fontSize: 13, fontWeight: 700 }}>{recordedAction}</span>
                <span><b style={{ display: "inline-block", padding: "5px 8px", border: `1px solid ${presentation.border}`, borderRadius: 99, background: presentation.background, color: presentation.color, fontSize: 12 }}>{presentation.label}</b><small style={{ display: "block", marginTop: 6, color: "#526b85", fontSize: 12, lineHeight: 1.35 }}>{presentation.detail}</small></span>
                <span style={{ color: "#4c6882", fontSize: 13, fontWeight: 650 }}>{state === "recovered" ? formatTimestamp(outcome.occurred_at) : "Not recovered yet"}</span>
                <span><strong style={{ display: "block", color: "#082f5c", fontSize: 15 }}>{formatMoney(value, outcome.currency)}</strong><small style={{ color: "#5d738c", fontSize: 12 }}>{state === "recovered" ? "Recovered" : state === "protected" ? "Withdrawn, not revenue" : state === "while_open" ? "Shown beside recovered" : state === "double" ? "Not counted yet" : "Not revenue"}</small></span>
                <span style={{ display: "inline-flex", alignItems: "center", gap: 5, color: "#1e63c6", fontSize: 13, fontWeight: 800 }}>Open proof <ArrowUpRight size={15} /></span>
              </Link>
            );
          })}
        </div>
        {shown.length < filtered.length ? <div style={{ display: "flex", justifyContent: "center", paddingTop: 16 }}><button type="button" onClick={() => setVisibleCount((count) => count + LEDGER_PAGE_SIZE)} style={{ minHeight: 42, padding: "0 18px", border: "1px solid #9fc2f4", borderRadius: 9, background: "#f4f8ff", color: "#185bb8", fontWeight: 800, cursor: "pointer" }}>Load {Math.min(LEDGER_PAGE_SIZE, filtered.length - shown.length)} more records</button></div> : null}
      </section>
    </div>
  );
}
