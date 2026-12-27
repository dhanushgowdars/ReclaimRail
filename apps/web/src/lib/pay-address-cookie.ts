/**
 * The secret of a customer's address leaves the address bar before Razorpay's script is loaded.
 *
 * The first request stores it in a cookie that no script can read, and goes on to a page whose
 * address holds only a name made from it. The name opens nothing without the cookie.
 */
export const PAGE_NAME = /^p-[0-9a-f]{24}$/;
export const COOKIE_PATH = "/api/pay-addresses";
// The server decides when an address ends, after one day at the latest.
export const COOKIE_SECONDS = 24 * 60 * 60;

export const cookieName = (page: string): string => `reclaimrail_pay_${page}`;

export async function pageNameOf(token: string): Promise<string> {
  const text = new TextEncoder().encode(`reclaimrail.pay-page.v1.${token}`);
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", text));
  return `p-${Array.from(digest.slice(0, 12), (byte) => byte.toString(16).padStart(2, "0")).join("")}`;
}
