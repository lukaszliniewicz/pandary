import { api, ApiError } from "$lib/api/client";

const TOKEN_KEY = "token";

/** Whether this server can send a link at all. */
export async function passwordResetAvailable(): Promise<boolean> {
  const status = await api<{ password_reset_available?: boolean }>(
    "/auth/status",
  );
  return status.password_reset_available === true;
}

export function requestPasswordReset(
  email: string,
  verificationToken: string | null,
): Promise<void> {
  return api<void>("/auth/password-reset", {
    method: "POST",
    json: {
      email,
      ...(verificationToken ? { verification: verificationToken } : {}),
    },
  });
}

export function confirmPasswordReset(
  token: string,
  password: string,
): Promise<void> {
  return api<void>("/auth/password-reset/confirm", {
    method: "POST",
    json: { token, new_password: password },
  });
}

/** The link carries its token in the fragment, which browsers do not send. */
export function tokenFromFragment(hash: string): string | null {
  return new URLSearchParams(hash.replace(/^#/, "")).get(TOKEN_KEY) || null;
}

export function resetLinkInvalid(reason: unknown): boolean {
  if (!(reason instanceof ApiError)) return false;
  const detail = (reason.detail as { detail?: { code?: unknown } } | null)
    ?.detail;
  return detail?.code === "reset_token_invalid";
}
