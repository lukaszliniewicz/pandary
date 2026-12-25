import type { BreadcrumbPart } from "$lib/api/types";
import { t } from "$lib/i18n";

/** Displays a record code as `#12`; an absent code displays as nothing. */
export function formatCode(code: string | null | undefined): string {
  const value = code?.trim();
  return value ? `#${value}` : "";
}

/** Appends ` #code` to a label when the record has a code. */
export function withCode(
  label: string,
  code: string | null | undefined,
): string {
  const formatted = formatCode(code);
  return formatted ? `${label} ${formatted}` : label;
}

export function breadcrumbPartLabel(part: BreadcrumbPart): string {
  return withCode(part.name || part.kind_key, part.code);
}

export function formatBreadcrumb(
  parts: readonly BreadcrumbPart[],
  empty = t("Loose / unassigned"),
): string {
  return parts.map(breadcrumbPartLabel).join(" / ") || empty;
}

/**
 * The display form the server derives from typed text before comparing codes:
 * NFKC, trimmed, with each run of whitespace replaced by `_`.
 */
export function normalizeCodeInput(raw: string): string {
  return raw.normalize("NFKC").trim().replace(/\s+/gu, "_");
}

/**
 * Explains a server-side substitution, such as a suffix added because the
 * typed code was taken. Returns null when the assigned code is what was typed
 * (ignoring case and whitespace normalisation).
 */
export function codeSubstitutionNotice(
  requested: string,
  assigned: string | null | undefined,
  noun: "record" | "place" = "record",
): string | null {
  const typed = normalizeCodeInput(requested);
  if (!typed || !assigned) return null;
  if (typed.toLowerCase() === assigned.toLowerCase()) return null;
  return noun === "place"
    ? t("{typed} was taken, so this place is {assigned}.", { typed, assigned })
    : t("{typed} was taken, so this record is {assigned}.", {
        typed,
        assigned,
      });
}
