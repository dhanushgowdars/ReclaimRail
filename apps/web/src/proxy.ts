import { NextRequest, NextResponse } from "next/server";

import {
  reviewerSessionCookieName,
  verifyReviewerSessionToken,
} from "@/lib/reviewer-session";
import {
  COOKIE_PATH,
  COOKIE_SECONDS,
  PAGE_NAME,
  cookieName,
  pageNameOf,
} from "@/lib/pay-address-cookie";

const PUBLIC_PATHS = new Set([
  "/access",
  "/api/reviewer/session",
  // The two questions of a customer's page. The address itself is their only permission.
  "/api/pay-addresses/open",
  "/api/pay-addresses/report",
]);
// The page of a customer, and nothing below it.
const PAY_ADDRESS = /^\/r\/[A-Za-z0-9_-]{1,200}$/;

async function payAddress(request: NextRequest): Promise<NextResponse> {
  const last = request.nextUrl.pathname.slice("/r/".length);
  let response: NextResponse;
  if (PAGE_NAME.test(last)) {
    response = NextResponse.next();
  } else {
    const page = await pageNameOf(last);
    // Next.js wants a whole address here and sends only its path on, so the customer stays on the
    // name that they used, also behind another server.
    response = NextResponse.redirect(new URL(`/r/${page}`, request.url), 303);
    response.cookies.set(cookieName(page), last, {
      httpOnly: true,
      maxAge: COOKIE_SECONDS,
      path: COOKIE_PATH,
      sameSite: "strict",
      secure: process.env.NODE_ENV === "production",
    });
  }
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
  if (PAY_ADDRESS.test(pathname)) return payAddress(request);
  if (pathname.startsWith("/r/")) {
    // A damaged address, for example with a full stop behind it. It may still hold the secret, so
    // it is not carried into the address of another page.
    return new NextResponse("Please open the link again as the shop gave it to you.", {
      status: 404,
      headers: {
        "Cache-Control": "no-store",
        "Content-Type": "text/plain; charset=utf-8",
        "Referrer-Policy": "no-referrer",
      },
    });
  }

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
