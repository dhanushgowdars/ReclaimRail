import { forwardOperatorDecision, isUuid } from "@/lib/operator-proxy";

export async function POST(
  request: Request,
  { params }: { params: Promise<{ registrationId: string }> },
): Promise<Response> {
  const { registrationId } = await params;
  if (!isUuid(registrationId)) {
    return Response.json({ detail: "A valid registration ID is required" }, { status: 400 });
  }
  return forwardOperatorDecision(request, `/recovery/order-registrations/${registrationId}/decision`);
}
