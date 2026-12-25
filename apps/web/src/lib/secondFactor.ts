import { api, ApiError } from "$lib/api/client";
import { t } from "$lib/i18n";

export interface SecondFactorStatus {
  enabled: boolean;
  confirmed_at: string | null;
  recovery_codes_left: number;
}

export interface SecondFactorSetup {
  /** The key as Base32, for typing it into an app. */
  secret: string;
  otpauth_uri: string;
}

interface RecoveryCodes {
  recovery_codes: string[];
}

export function secondFactorStatus(): Promise<SecondFactorStatus> {
  return api<SecondFactorStatus>("/auth/second-factor");
}

export function startSecondFactor(
  password: string,
): Promise<SecondFactorSetup> {
  return api<SecondFactorSetup>("/auth/second-factor/setup", {
    method: "POST",
    json: { current_password: password },
  });
}

export async function confirmSecondFactor(code: string): Promise<string[]> {
  const answer = await api<RecoveryCodes>("/auth/second-factor/confirm", {
    method: "POST",
    json: { code },
  });
  return answer.recovery_codes;
}

export async function replaceRecoveryCodes(
  password: string,
  code: string,
): Promise<string[]> {
  const answer = await api<RecoveryCodes>(
    "/auth/second-factor/recovery-codes",
    { method: "POST", json: { current_password: password, code } },
  );
  return answer.recovery_codes;
}

export function turnOffSecondFactor(
  password: string,
  code: string,
): Promise<void> {
  return api<void>("/auth/second-factor/disable", {
    method: "POST",
    json: { current_password: password, code },
  });
}

function nestedDetail(reason: unknown): Record<string, unknown> | null {
  if (!(reason instanceof ApiError)) return null;
  const body = reason.detail;
  if (!body || typeof body !== "object" || !("detail" in body)) return null;
  const nested = (body as { detail: unknown }).detail;
  return nested && typeof nested === "object"
    ? (nested as Record<string, unknown>)
    : null;
}

/** The challenge to answer when a right password still needs a code. */
export function secondFactorChallenge(reason: unknown): string | null {
  const detail = nestedDetail(reason);
  return detail?.code === "second_factor_required" &&
    typeof detail.challenge === "string"
    ? detail.challenge
    : null;
}

/** What proves that the person at the keyboard owns the account. */
export interface IdentityProof {
  current_password: string;
  code?: string;
}

/** The password was right, and a code is needed as well. */
export function secondFactorCodeMissing(reason: unknown): boolean {
  return nestedDetail(reason)?.code === "second_factor_code_required";
}

export function secondFactorExpired(reason: unknown): boolean {
  return nestedDetail(reason)?.code === "second_factor_expired";
}

export function withRetryTime(message: string, seconds: number | null): string {
  if (seconds === null) return message;
  const minutes = Math.ceil(seconds / 60);
  const when =
    seconds < 90
      ? t("in about a minute")
      : t("in about {minutes, plural, one {# minute} other {# minutes}}", {
          minutes,
        });
  // The server answers in the same language, so its "later" can become a time.
  const later = t("Try again later");
  return message.includes(later)
    ? message.replace(later, t("Try again {when}", { when }))
    : `${message} ${t("Try again {when}.", { when })}`;
}

/** What to tell the person after a password or a code was refused. */
export function secondFactorProblem(reason: unknown): string {
  if (!(reason instanceof ApiError))
    return t("Pandary could not reach the server. Try again.");
  const code = nestedDetail(reason)?.code;
  if (code === "invalid_password")
    return t("That is not your current password.");
  if (code === "second_factor_wrong")
    return t(
      "That code does not work. Codes change every 30 seconds, and each works once.",
    );
  return withRetryTime(reason.message, reason.retryAfter);
}

/** The key in groups of four, which is easier to type. */
export function groupedKey(secret: string): string {
  return secret.match(/.{1,4}/g)?.join(" ") ?? secret;
}

export function recoveryCodesFile(account: string, codes: string[]): string {
  return [
    t("Pandary recovery codes"),
    t("Account: {account}", { account }),
    t("Server: {origin}", { origin: window.location.origin }),
    "",
    t("Each code works once, in place of a code from your authenticator app."),
    "",
    ...codes,
    "",
  ].join("\n");
}
