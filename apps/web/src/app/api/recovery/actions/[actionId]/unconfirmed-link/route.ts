import { forwardOperatorDecision, isUuid } from "@/lib/operator-proxy";

export async function POST(
  request: Request,
  { params }: { params: Promise<{ actionId: string }> },
): Promise<Response> {
  const { actionId } = await params;
  if (!isUuid(actionId)) {
    return Response.json({ detail: "A valid action ID is required" }, { status: 400 });
  }
  return forwardOperatorDecision(request, `/recovery/actions/${actionId}/unconfirmed-link`);
}
