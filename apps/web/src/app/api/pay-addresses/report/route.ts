import type { NextRequest } from "next/server";

import { forwardPayAddress } from "@/lib/pay-address-proxy";

export async function POST(request: NextRequest): Promise<Response> {
  return forwardPayAddress(request, "report", [
    "razorpay_payment_id",
    "razorpay_signature",
  ]);
}
