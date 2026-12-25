const LOGIN_PATH = "/login";
const SETUP_PATH = "/setup";
export const HELP_PATH = "/help";
export const RESET_PASSWORD_PATH = "/reset-password";
export const SHARED_PATH = "/shared";

const NAVIGATION_ORIGIN = "https://pandary.invalid";

export type AuthenticationNavigationState =
  | { status: "loading" }
  | { status: "anonymous"; bootstrapped: boolean }
  | { status: "authenticated"; mustChangePassword: boolean };

export function isAuthenticationPath(pathname: string): boolean {
  return pathname === LOGIN_PATH || pathname === SETUP_PATH;
}

export function isPublicPath(pathname: string): boolean {
  return (
    isAuthenticationPath(pathname) ||
    pathname === HELP_PATH ||
    pathname === RESET_PASSWORD_PATH ||
    pathname === SHARED_PATH
  );
}

export function returnLocation(url: URL): string {
  return `${url.pathname}${url.search}${url.hash}`;
}

export function authenticationLocation(
  bootstrapped: boolean,
  returnTo: string,
): string {
  const path = bootstrapped ? LOGIN_PATH : SETUP_PATH;
  const query = new URLSearchParams({ returnTo });
  return `${path}?${query.toString()}`;
}

export function safeReturnLocation(
  candidate: string | null,
  fallback = "/",
): string {
  if (!candidate || !candidate.startsWith("/") || candidate.startsWith("//")) {
    return fallback;
  }

  try {
    const parsed = new URL(candidate, NAVIGATION_ORIGIN);
    if (
      parsed.origin !== NAVIGATION_ORIGIN ||
      isAuthenticationPath(parsed.pathname)
    ) {
      return fallback;
    }
    return returnLocation(parsed);
  } catch {
    return fallback;
  }
}

export function authenticationRedirect(
  state: AuthenticationNavigationState,
  url: URL,
): string | null {
  if (
    state.status === "loading" ||
    url.pathname === RESET_PASSWORD_PATH ||
    url.pathname === SHARED_PATH
  )
    return null;

  const authenticationPath = isAuthenticationPath(url.pathname);
  if (state.status === "anonymous") {
    const expectedPath = state.bootstrapped ? LOGIN_PATH : SETUP_PATH;
    if (url.pathname === HELP_PATH || url.pathname === expectedPath)
      return null;
    const requested = authenticationPath
      ? safeReturnLocation(url.searchParams.get("returnTo"))
      : returnLocation(url);
    return authenticationLocation(state.bootstrapped, requested);
  }

  if (state.mustChangePassword || !authenticationPath) return null;
  return safeReturnLocation(url.searchParams.get("returnTo"));
}
