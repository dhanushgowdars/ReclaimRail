import { forwardOperatorDecision, isUuid } from "@/lib/operator-proxy";

export async function POST(
  request: Request,
  { params }: { params: Promise<{ approvalId: string }> },
): Promise<Response> {
  const { approvalId } = await params;
  if (!isUuid(approvalId)) {
    return Response.json({ detail: "A valid approval ID is required" }, { status: 400 });
  }
  return forwardOperatorDecision(request, `/recovery/approvals/${approvalId}/decision`);
}
