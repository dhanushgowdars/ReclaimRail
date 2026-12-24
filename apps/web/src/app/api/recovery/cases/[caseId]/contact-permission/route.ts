import { forwardOperatorDecision, isUuid } from "@/lib/operator-proxy";

export async function POST(
  request: Request,
  { params }: { params: Promise<{ caseId: string }> },
): Promise<Response> {
  const { caseId } = await params;
  if (!isUuid(caseId)) {
    return Response.json({ detail: "A valid case ID is required" }, { status: 400 });
  }
  return forwardOperatorDecision(request, `/recovery/cases/${caseId}/contact-permission`);
}
