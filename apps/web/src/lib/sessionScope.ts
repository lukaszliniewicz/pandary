import type { AuthState } from "$lib/stores/auth";

export function sessionScope(
  session: Extract<AuthState, { status: "authenticated" }>["session"],
): [string, string, string, string | null, string] {
  return [
    session.account_id,
    session.workspace_id,
    session.session_id,
    session.device_id,
    session.role,
  ];
}

export function sessionIdentity(state: AuthState): string | null {
  if (state.status !== "authenticated") return null;
  return JSON.stringify(sessionScope(state.session));
}
