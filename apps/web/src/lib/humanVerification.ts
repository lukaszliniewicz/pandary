import { api } from "$lib/api/client";
import { t } from "$lib/i18n";

/** The check this server uses; another provider would join this union. */
type HumanVerificationProvider = "turnstile";

/** How this server checks that a sign-in comes from a person, if at all. */
export interface SignInVerification {
  provider: HumanVerificationProvider | null;
  required: boolean;
  turnstile_site_key: string | null;
  turnstile_action: string | null;
}

const VERIFICATION_CODES = [
  "verification_required",
  "verification_failed",
  "verification_unavailable",
] as const;
export type VerificationCode = (typeof VERIFICATION_CODES)[number];

export function verificationCode(detail: unknown): VerificationCode | null {
  if (!detail || typeof detail !== "object" || !("detail" in detail)) {
    return null;
  }
  const nested = (detail as { detail: unknown }).detail;
  if (!nested || typeof nested !== "object" || !("code" in nested)) {
    return null;
  }
  const code = (nested as { code: unknown }).code;
  return VERIFICATION_CODES.find((known) => known === code) ?? null;
}

export function signInVerification(): Promise<SignInVerification> {
  return api<SignInVerification>("/auth/verification");
}

interface TurnstileOptions {
  sitekey: string;
  action?: string;
  theme?: "auto" | "light" | "dark";
  size?: "normal" | "flexible" | "compact";
  language?: string;
  callback?: (token: string) => void;
  "error-callback"?: () => void;
  "expired-callback"?: () => void;
  "timeout-callback"?: () => void;
}

export interface Turnstile {
  render(container: HTMLElement, options: TurnstileOptions): string;
  reset(widgetId: string): void;
  remove(widgetId: string): void;
}

const TURNSTILE_SCRIPT =
  "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
let turnstileLoading: Promise<Turnstile> | null = null;

/** Load Cloudflare's script once, only on a page that needs the widget. */
export function loadTurnstile(): Promise<Turnstile> {
  const ready = (window as { turnstile?: Turnstile }).turnstile;
  if (ready) return Promise.resolve(ready);
  turnstileLoading ??= new Promise<Turnstile>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = TURNSTILE_SCRIPT;
    script.async = true;
    script.onload = () => {
      const loaded = (window as { turnstile?: Turnstile }).turnstile;
      if (loaded) resolve(loaded);
      else reject(new Error(t("Turnstile did not start")));
    };
    script.onerror = () => reject(new Error(t("Turnstile could not load")));
    document.head.append(script);
  }).catch((error: unknown) => {
    turnstileLoading = null;
    document.querySelector(`script[src="${TURNSTILE_SCRIPT}"]`)?.remove();
    throw error;
  });
  return turnstileLoading;
}
