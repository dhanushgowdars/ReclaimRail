import type { NextRequest } from "next/server";

import { PAGE_NAME, cookieName } from "@/lib/pay-address-cookie";
import { requestHasSameOrigin } from "@/lib/same-origin";

const MAX_REQUEST_BYTES = 2048;
const TIMEOUT_MILLISECONDS = 25_000;

function answer(body: string, status: number): Response {
  return new Response(body, {
    status,
    headers: { "Cache-Control": "no-store", "Content-Type": "application/json" },
  });
}

const problem = (detail: string, status: number) => answer(JSON.stringify({ detail }), status);

/**
 * Hands a question of the customer's page to the API. The secret comes from the cookie, which no
 * script can read, and stands only in the body. No access token of ours goes along: the address itself is the only permission.
 */
export async function forwardPayAddress(
  request: NextRequest,
  path: "open" | "report",
  fields: readonly string[],
): Promise<Response> {
  if (!requestHasSameOrigin(request)) return problem("Not allowed", 403);
  const text = await request.text();
  if (text.length > MAX_REQUEST_BYTES) return problem("Too large", 413);

  let sent: unknown;
  try {
    sent = JSON.parse(text);
  } catch {
    return problem("Not valid", 400);
  }
  if (typeof sent !== "object" || sent === null) return problem("Not valid", 400);
  const page = (sent as Record<string, unknown>).page;
  if (typeof page !== "string" || !PAGE_NAME.test(page)) return problem("Not valid", 400);
  const token = request.cookies.get(cookieName(page))?.value;
  if (!token) return problem("The address is not known here", 401);
  const known: Record<string, string> = { token };
  for (const field of fields) {
    const value = (sent as Record<string, unknown>)[field];
    if (typeof value !== "string" || value.length === 0) return problem("Not valid", 400);
    known[field] = value;
  }

  const api = process.env.RECLAIMRAIL_API_BASE_URL?.replace(/\/$/, "") ?? "http://127.0.0.1:8000";
  try {
    const upstream = await fetch(`${api}/pay-addresses/${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(known),
      cache: "no-store",
      signal: AbortSignal.timeout(TIMEOUT_MILLISECONDS),
    });
    return upstream.ok
      ? answer(await upstream.text(), 200)
      : problem("Not available", upstream.status >= 500 ? 503 : upstream.status);
  } catch {
    // Nothing about the address or the error is written to the log.
    return problem("Not available", 503);
  }
}
