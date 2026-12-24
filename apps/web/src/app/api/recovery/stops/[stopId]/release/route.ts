import { forwardOperatorDecision, isUuid } from "@/lib/operator-proxy";

export async function POST(
  request: Request,
  { params }: { params: Promise<{ stopId: string }> },
): Promise<Response> {
  const { stopId } = await params;
  if (!isUuid(stopId)) {
    return Response.json({ detail: "A valid stop ID is required" }, { status: 400 });
  }
  return forwardOperatorDecision(request, `/recovery/stops/${stopId}/release`);
}
