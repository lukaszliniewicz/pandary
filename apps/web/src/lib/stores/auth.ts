import { writable } from "svelte/store";
import { api, ApiError } from "$lib/api/client";
import { browserDevice } from "$lib/browserDevice";
import type { AuthResponse, Session } from "$lib/api/types";

export type BootstrapCapabilityState =
  | "bootstrapped"
  | "available"
  | "expired"
  | "consumed"
  | "revoked"
  | "unavailable";

interface BootstrapStatusResponse {
  bootstrapped: unknown;
  bootstrap_token_required: unknown;
  bootstrap_available: unknown;
  bootstrap_state: unknown;
  expires_at: unknown;
  installation_id: unknown;
  canonical_origin: unknown;
}

interface BootstrapCapabilityDetails {
  bootstrapped: boolean;
  bootstrapTokenRequired: boolean;
  bootstrapAvailable: boolean;
  bootstrapState: BootstrapCapabilityState;
  bootstrapExpiresAt: string | null;
  installationId: string | null;
  canonicalOrigin: string | null;
}

export type AuthState =
  | {
      status: "loading";
      bootstrapped: boolean | null;
      bootstrapTokenRequired: boolean | null;
      bootstrapAvailable: boolean | null;
      bootstrapState: BootstrapCapabilityState | null;
      bootstrapExpiresAt: string | null;
      installationId: string | null;
      canonicalOrigin: string | null;
      session: null;
    }
  | ({ status: "anonymous"; session: null } & BootstrapCapabilityDetails)
  | ({
      status: "authenticated";
      session: Session;
    } & BootstrapCapabilityDetails);

export const authState = writable<AuthState>({
  status: "loading",
  bootstrapped: null,
  bootstrapTokenRequired: null,
  bootstrapAvailable: null,
  bootstrapState: null,
  bootstrapExpiresAt: null,
  installationId: null,
  canonicalOrigin: null,
  session: null,
});

let initialized = false;
let sessionAuthority = 0;
let authReadRevision = 0;
let sessionRequestTail: Promise<void> = Promise.resolve();
let pendingSessionRequests = 0;

const bootstrapCapabilityStates = new Set<BootstrapCapabilityState>([
  "bootstrapped",
  "available",
  "expired",
  "consumed",
  "revoked",
  "unavailable",
]);

function fallbackAnonymousState(): AuthState {
  return {
    status: "anonymous",
    // If status is unavailable, preserving the existing conservative login route
    // avoids exposing first-owner fields with an unknown capability state.
    bootstrapped: true,
    bootstrapTokenRequired: false,
    bootstrapAvailable: false,
    bootstrapState: "bootstrapped",
    bootstrapExpiresAt: null,
    installationId: null,
    canonicalOrigin: null,
    session: null,
  };
}

function unavailableSetupState(): AuthState {
  return {
    status: "anonymous",
    bootstrapped: false,
    bootstrapTokenRequired: false,
    bootstrapAvailable: false,
    bootstrapState: "unavailable",
    bootstrapExpiresAt: null,
    installationId: null,
    canonicalOrigin: null,
    session: null,
  };
}

function unavailableCapabilityDetails(): BootstrapCapabilityDetails {
  return {
    bootstrapped: false,
    bootstrapTokenRequired: false,
    bootstrapAvailable: false,
    bootstrapState: "unavailable",
    bootstrapExpiresAt: null,
    installationId: null,
    canonicalOrigin: null,
  };
}

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

function capabilityDetails(
  status: BootstrapStatusResponse,
): BootstrapCapabilityDetails {
  if (
    typeof status.bootstrapped !== "boolean" ||
    typeof status.bootstrap_token_required !== "boolean" ||
    typeof status.bootstrap_available !== "boolean" ||
    !bootstrapCapabilityStates.has(
      status.bootstrap_state as BootstrapCapabilityState,
    ) ||
    !isNullableString(status.expires_at) ||
    !isNullableString(status.installation_id) ||
    !isNullableString(status.canonical_origin)
  ) {
    return unavailableCapabilityDetails();
  }

  const bootstrapState = status.bootstrap_state as BootstrapCapabilityState;
  if (status.bootstrapped) {
    if (
      bootstrapState !== "bootstrapped" ||
      status.bootstrap_token_required ||
      status.bootstrap_available
    ) {
      return unavailableCapabilityDetails();
    }
    return {
      bootstrapped: true,
      bootstrapTokenRequired: false,
      bootstrapAvailable: false,
      bootstrapState: "bootstrapped",
      bootstrapExpiresAt: status.expires_at,
      installationId: status.installation_id,
      canonicalOrigin: status.canonical_origin,
    };
  }

  const available = bootstrapState === "available";
  const capabilityState = [
    "available",
    "expired",
    "consumed",
    "revoked",
  ].includes(bootstrapState);
  if (
    bootstrapState === "bootstrapped" ||
    status.bootstrap_available !== available ||
    (bootstrapState === "unavailable" && status.expires_at !== null) ||
    (capabilityState &&
      (typeof status.expires_at !== "string" ||
        typeof status.installation_id !== "string" ||
        typeof status.canonical_origin !== "string"))
  ) {
    return unavailableCapabilityDetails();
  }

  return {
    bootstrapped: false,
    bootstrapTokenRequired: status.bootstrap_token_required,
    bootstrapAvailable: available,
    bootstrapState,
    bootstrapExpiresAt: status.expires_at,
    installationId: status.installation_id,
    canonicalOrigin: status.canonical_origin,
  };
}

function authenticatedState(session: Session): AuthState {
  return {
    status: "authenticated",
    bootstrapped: true,
    bootstrapTokenRequired: false,
    bootstrapAvailable: false,
    bootstrapState: "bootstrapped",
    bootstrapExpiresAt: null,
    installationId: null,
    canonicalOrigin: null,
    session,
  };
}

function beginSessionRequest<T>(
  request: () => Promise<T>,
  { replacesSession = false }: { replacesSession?: boolean } = {},
): {
  authority: number;
  result: Promise<T>;
} {
  const authority = ++sessionAuthority;
  pendingSessionRequests += 1;

  const queuedRequest = sessionRequestTail.then(async () => {
    try {
      const response = await request();
      if (replacesSession) {
        // Even a superseded successful POST replaced the browser cookie. Hide
        // the previous workspace before releasing the next queued request.
        // Anonymous login/setup forms remain mounted during confirmation.
        authState.update((state) =>
          state.status === "authenticated"
            ? { ...state, status: "loading", session: null }
            : state,
        );
      }
      return response;
    } catch (error) {
      if (authority === sessionAuthority) {
        authState.update((state) =>
          state.status === "loading" ? fallbackAnonymousState() : state,
        );
      }
      throw error;
    }
  });
  const result = queuedRequest.finally(() => {
    pendingSessionRequests -= 1;
  });
  sessionRequestTail = result.then(
    () => undefined,
    () => undefined,
  );

  return { authority, result };
}

async function readAuth(
  expectedAuthority: number,
  fallback?: () => AuthState,
  propagateFailure = false,
): Promise<void> {
  if (expectedAuthority !== sessionAuthority) return;
  const revision = ++authReadRevision;
  const isCurrent = () =>
    expectedAuthority === sessionAuthority && revision === authReadRevision;

  try {
    let session: Session;
    try {
      session = await api<Session>("/auth/me");
    } catch (error) {
      if (!isCurrent()) return;
      if (!(error instanceof ApiError) || error.status !== 401) throw error;

      const status = capabilityDetails(
        await api<BootstrapStatusResponse>("/auth/status"),
      );
      if (!isCurrent()) return;
      authState.set({ status: "anonymous", ...status, session: null });
      return;
    }

    if (!isCurrent()) return;
    authState.set(authenticatedState(session));
  } catch (error) {
    if (!isCurrent()) return;
    if (fallback) {
      authState.set(fallback());
      if (!propagateFailure) return;
    } else {
      // A newer refresh may supersede session confirmation. Its failure must
      // still resolve the loading boundary without restoring an old session.
      authState.update((state) =>
        state.status === "loading" ? fallbackAnonymousState() : state,
      );
    }
    throw error;
  }
}

async function confirmSessionChange(authority: number): Promise<void> {
  if (authority !== sessionAuthority) return;
  await readAuth(authority, fallbackAnonymousState, true);
}

async function refreshAuthAfterSessionRequests(
  fallback?: () => AuthState,
): Promise<void> {
  while (pendingSessionRequests > 0) {
    await sessionRequestTail;
  }
  await readAuth(sessionAuthority, fallback);
}

export async function refreshAuth(): Promise<void> {
  await refreshAuthAfterSessionRequests();
}

export function initializeAuth(): void {
  if (initialized) return;
  initialized = true;
  void refreshAuthAfterSessionRequests(fallbackAnonymousState);
  window.addEventListener("pandary:unauthorized", () => {
    authReadRevision += 1;
    authState.set(fallbackAnonymousState());
    void refreshAuthAfterSessionRequests(fallbackAnonymousState);
  });
}

export async function login(
  email: string,
  password: string,
  workspaceSlug?: string,
  verification?: string | null,
): Promise<AuthResponse> {
  const { authority, result } = beginSessionRequest(
    () =>
      api<AuthResponse>("/auth/login", {
        method: "POST",
        json: {
          email,
          password,
          workspace_slug: workspaceSlug?.trim() || null,
          client_kind: "web",
          device: browserDevice(),
          ...(verification ? { verification } : {}),
        },
      }),
    { replacesSession: true },
  );
  const response = await result;
  if (authority === sessionAuthority) {
    await confirmSessionChange(authority);
  }
  return response;
}

/** The second step of `login`, for an account that also asks for a code. */
export async function answerSecondFactor(
  challenge: string,
  code: string,
  workspaceSlug?: string,
): Promise<AuthResponse> {
  const { authority, result } = beginSessionRequest(
    () =>
      api<AuthResponse>("/auth/login/second-factor", {
        method: "POST",
        json: {
          challenge,
          code,
          workspace_slug: workspaceSlug?.trim() || null,
          client_kind: "web",
          device: browserDevice(),
        },
      }),
    { replacesSession: true },
  );
  const response = await result;
  if (authority === sessionAuthority) {
    await confirmSessionChange(authority);
  }
  return response;
}

export async function bootstrap(input: {
  email: string;
  password: string;
  displayName: string;
  workspaceName: string;
  bootstrapToken: string;
}): Promise<AuthResponse> {
  let response: AuthResponse;
  const { authority, result } = beginSessionRequest(
    () =>
      api<AuthResponse>("/auth/bootstrap", {
        method: "POST",
        headers: input.bootstrapToken
          ? { "X-Pandary-Bootstrap-Token": input.bootstrapToken }
          : undefined,
        json: {
          email: input.email,
          password: input.password,
          display_name: input.displayName || null,
          workspace_name: input.workspaceName,
          client_kind: "web",
          device: browserDevice(),
        },
      }),
    { replacesSession: true },
  );
  try {
    response = await result;
  } catch (error) {
    if (
      authority === sessionAuthority &&
      error instanceof ApiError &&
      [409, 410].includes(error.status)
    ) {
      try {
        await readAuth(authority, () =>
          error.status === 410
            ? unavailableSetupState()
            : fallbackAnonymousState(),
        );
      } catch {
        // Keep the original bootstrap error even if recovery itself fails.
      }
    }
    throw error;
  }
  if (authority === sessionAuthority) {
    await confirmSessionChange(authority);
  }
  return response;
}

export async function logout(): Promise<void> {
  const { authority, result } = beginSessionRequest(() =>
    api<void>("/auth/logout", { method: "POST" }),
  );
  await result;
  if (authority !== sessionAuthority) return;

  authState.set(fallbackAnonymousState());
  await readAuth(authority, fallbackAnonymousState);
}

export async function switchWorkspace(
  workspaceId: string,
): Promise<AuthResponse> {
  const { authority, result } = beginSessionRequest(
    () =>
      api<AuthResponse>("/auth/switch-workspace", {
        method: "POST",
        json: { workspace_id: workspaceId },
      }),
    { replacesSession: true },
  );
  const response = await result;
  if (authority === sessionAuthority) {
    await confirmSessionChange(authority);
  }
  return response;
}

export async function changePassword(
  currentPassword: string,
  newPassword: string,
): Promise<void> {
  const { authority, result } = beginSessionRequest(() =>
    api<void>("/auth/change-password", {
      method: "POST",
      json: {
        current_password: currentPassword,
        new_password: newPassword,
      },
    }),
  );
  await result;
  if (authority === sessionAuthority) {
    await readAuth(authority);
  }
}
