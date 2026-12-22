import { OperationsPage } from "@/components/operations-page";
import { loadRecoveryDashboard, loadRecoveryStops, loadWorkerFleetHealth } from "@/lib/recovery-api";

export const dynamic = "force-dynamic";

export default async function SafetyControlsPage() {
  const [data, workerHealth, stops] = await Promise.all([
    loadRecoveryDashboard(100),
    loadWorkerFleetHealth().catch(() => null),
    loadRecoveryStops().catch(() => null),
  ]);
  return <OperationsPage section="controls" summary={data.summary} cases={data.cases.items} outcomes={data.outcomes.items} incidents={data.incidents} workerHealth={workerHealth} stops={stops} />;
}
