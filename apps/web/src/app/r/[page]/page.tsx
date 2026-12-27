import type { Metadata } from "next";

import { PayPage } from "@/components/pay-page";

// The name of the shop comes with the answer. Ours alone would only confuse its customer.
export const metadata: Metadata = {
  title: "Complete your payment",
  description: "Finish the payment for your order.",
  robots: { index: false, follow: false },
};

export default async function PayAddressPage({ params }: { params: Promise<{ page: string }> }) {
  const { page } = await params;
  return <PayPage page={page} />;
}
