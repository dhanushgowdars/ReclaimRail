import { NextRequest, NextResponse } from "next/server";

import {
  reviewerSessionCookieName,
  verifyReviewerSessionToken,
} from "@/lib/reviewer-session";

const PUBLIC_PATHS = new Set([
  "/access",
  "/api/reviewer/session",
  // The two questions of a customer's page. The address itself is their only permission.
  "/api/pay-addresses/open",
  "/api/pay-addresses/report",
]);
// The page of a customer, and nothing below it.
const PAY_ADDRESS = /^\/r\/[A-Za-z0-9_-]{1,200}$/;

function payAddress(): NextResponse {
  const response = NextResponse.next();
  // The address is a secret: other sites see only where our page is, never which one it was.
  response.headers.set("Referrer-Policy", "strict-origin");
  response.headers.set("Cache-Control", "no-store");
  response.headers.set("X-Robots-Tag", "noindex, nofollow");
  // Nobody may show it inside a page of their own.
  response.headers.set("Content-Security-Policy", "frame-ancestors 'none'");
  return response;
}

export async function proxy(request: NextRequest): Promise<NextResponse> {
  const { pathname, search } = request.nextUrl;
  if (PUBLIC_PATHS.has(pathname)) return NextResponse.next();
  if (PAY_ADDRESS.test(pathname)) return payAddress();

  const authenticated = await verifyReviewerSessionToken(
    request.cookies.get(reviewerSessionCookieName())?.value,
  );
  if (authenticated) return NextResponse.next();

  if (pathname.startsWith("/api/")) {
    return NextResponse.json(
      { detail: "Reviewer session required" },
      { status: 401, headers: { "Cache-Control": "no-store" } },
    );
  }

  const accessUrl = new URL("/access", request.url);
  const returnPath = `${pathname}${search}`;
  if (returnPath.startsWith("/") && !returnPath.startsWith("//")) {
    accessUrl.searchParams.set("next", returnPath);
  }
  return NextResponse.redirect(accessUrl);
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
