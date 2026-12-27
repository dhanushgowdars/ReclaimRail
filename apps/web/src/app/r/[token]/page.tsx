import type { Metadata } from "next";

import { PayPage } from "@/components/pay-page";

// The name of the shop comes with the answer. Ours alone would only confuse its customer.
export const metadata: Metadata = {
  title: "Complete your payment",
  description: "Finish the payment for your order.",
  robots: { index: false, follow: false },
};

export default async function PayAddressPage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return <PayPage token={token} />;
}
