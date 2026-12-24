import { CommandCenter } from "@/components/command-center";
import { loadLedgerPurchases, loadRecoveryDashboard, loadRecoveryStops } from "@/lib/recovery-api";

export const dynamic = "force-dynamic";

export default async function HomePage() {
  const [data, stops, doublePayments] = await Promise.all([
    loadRecoveryDashboard(100),
    loadRecoveryStops().catch(() => null),
    loadLedgerPurchases("possible_double_payment"),
  ]);
  return <CommandCenter summary={data.summary} cases={data.cases.items} doublePaymentCaseIds={doublePayments.map((purchase) => purchase.recovery_case_id)} activeStops={stops?.filter((stop) => stop.released_at === null).length ?? null} />;
}
