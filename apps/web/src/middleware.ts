import { NextResponse, type NextRequest } from "next/server";

const SESSION_COOKIE = "anvil_session";
const PUBLIC_PATHS = ["/login", "/signup"];

/**
 * Cookie-presence gate. The cookie is signed and validated by the API on every
 * call — this only decides which shell to show, so a stale cookie just means
 * one 401 and a client-side bounce to /login.
 */
export function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;
  const hasSession = request.cookies.has(SESSION_COOKIE);
  const isLanding = pathname === "/";
  const isAuthPage = PUBLIC_PATHS.some((p) => pathname.startsWith(p));

  if (!hasSession && !isLanding && !isAuthPage) {
    const url = request.nextUrl.clone();
    url.pathname = "/login";
    url.search =
      pathname === "/home" ? "" : `?next=${encodeURIComponent(pathname + request.nextUrl.search)}`;
    return NextResponse.redirect(url);
  }

  if (hasSession && (isLanding || isAuthPage)) {
    const url = request.nextUrl.clone();
    url.pathname = "/home";
    url.search = "";
    return NextResponse.redirect(url);
  }

  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!api|_next/static|_next/image|favicon.ico).*)"],
};
