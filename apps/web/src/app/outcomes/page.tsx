import { OperationsPage } from "@/components/operations-page";
import {
  LEDGER_ENTRIES,
  loadLedgerPurchases,
  loadRecoveryDashboard,
  loadRecoveryOutcomeHistory,
} from "@/lib/recovery-api";

export const dynamic = "force-dynamic";

export default async function OutcomesPage({
  searchParams,
}: {
  searchParams: Promise<{ entry?: string | string[] }>;
}) {
  const requested = (await searchParams).entry;
  const entry = LEDGER_ENTRIES.find((candidate) => candidate === requested) ?? "recovered";
  const [data, outcomes, recoveredPurchases, paidWhileOpen, openedPurchases] = await Promise.all([
    loadRecoveryDashboard(),
    loadRecoveryOutcomeHistory(),
    loadLedgerPurchases("recovered"),
    loadLedgerPurchases("paid_while_address_open"),
    entry === "recovered" ? null : loadLedgerPurchases(entry),
  ]);
  return <OperationsPage section="outcomes" summary={data.summary} cases={data.cases.items} outcomes={outcomes} incidents={data.incidents} ledger={{ entry, purchases: openedPurchases ?? recoveredPurchases, recovered: recoveredPurchases, paidWhileOpen }} />;
}

