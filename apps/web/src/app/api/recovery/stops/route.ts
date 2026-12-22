import { forwardOperatorDecision } from "@/lib/operator-proxy";

export async function POST(request: Request): Promise<Response> {
  return forwardOperatorDecision(request, "/recovery/stops");
}
