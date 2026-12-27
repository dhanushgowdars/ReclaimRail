import { forwardPayAddress } from "@/lib/pay-address-proxy";

export async function POST(request: Request): Promise<Response> {
  return forwardPayAddress(request, "open", ["token"]);
}
