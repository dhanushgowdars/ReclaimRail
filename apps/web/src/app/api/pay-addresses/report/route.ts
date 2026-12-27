import { forwardPayAddress } from "@/lib/pay-address-proxy";

export async function POST(request: Request): Promise<Response> {
  return forwardPayAddress(request, "report", [
    "token",
    "razorpay_payment_id",
    "razorpay_signature",
  ]);
}
