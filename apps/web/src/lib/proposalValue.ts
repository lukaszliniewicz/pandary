/**
 * A deliberately presentation-only view of a model proposal value.
 *
 * The value returned by the API remains the source of truth for edit and
 * accept actions. This formatter only prevents structured values from
 * turning into opaque JSON in the review list.
 */
import { formatMoneyValue } from "$lib/money";
import { t } from "$lib/i18n";

export interface ProposalValueDisplay {
  text: string;
  /** Whether the value has additional structured details for inspection. */
  inspectable: boolean;
  /** A safe, pretty-printed representation for an explicit details view. */
  details: string | null;
}

type ValueRecord = Record<string, unknown>;

function recordValue(value: unknown): ValueRecord | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as ValueRecord)
    : null;
}

function scalarText(value: unknown): string | null {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean")
    return String(value);
  if (value instanceof Date) return value.toISOString();
  return null;
}

function namedText(value: ValueRecord): string | null {
  for (const key of ["display_name", "displayName", "title", "name", "label"]) {
    const candidate = scalarText(value[key]);
    if (candidate?.trim()) return candidate;
  }
  return null;
}

function formatNested(value: unknown): string | null {
  const scalar = scalarText(value);
  if (scalar !== null) return scalar;
  const record = recordValue(value);
  if (!record) return null;
  return namedText(record);
}

function formatRange(value: ValueRecord): string | null {
  const minimum = value.min ?? value.minimum ?? value.from;
  const maximum = value.max ?? value.maximum ?? value.to;
  const lower = formatNested(minimum);
  const upper = formatNested(maximum);
  if (lower !== null && upper !== null) return `${lower}–${upper}`;
  if (lower !== null) return t("At least {lower}", { lower });
  if (upper !== null) return t("Up to {upper}", { upper });
  return null;
}

function formatMeasurement(value: ValueRecord): string | null {
  const amount =
    value.value ?? value.amount ?? value.quantity ?? value.magnitude;
  const formattedAmount = formatNested(amount);
  if (formattedAmount === null) return null;
  const unit = formatNested(value.unit ?? value.units ?? value.unit_name);
  return unit ? `${formattedAmount} ${unit}` : formattedAmount;
}

function safeDetails(value: unknown): string {
  try {
    const serialized = JSON.stringify(value, null, 2);
    return serialized === undefined
      ? t("Structured value is not available for inspection.")
      : serialized;
  } catch {
    return t("Structured value is not available for inspection.");
  }
}

function fallback(value: unknown): ProposalValueDisplay {
  return {
    text: t("Structured value"),
    inspectable: value !== null && typeof value === "object",
    details:
      value !== null && typeof value === "object" ? safeDetails(value) : null,
  };
}

/** Format a known proposal value without mutating or serializing its payload. */
export function formatProposalValue(value: unknown): ProposalValueDisplay {
  const scalar = scalarText(value);
  if (scalar !== null)
    return { text: scalar, inspectable: false, details: null };

  if (Array.isArray(value)) {
    if (value.length === 0)
      return { text: t("No values"), inspectable: false, details: null };
    const parts = value.map(formatProposalValue);
    return {
      text: parts.map((part) => part.text).join(", "),
      inspectable: parts.some((part) => part.inspectable),
      details: parts.some((part) => part.inspectable)
        ? safeDetails(value)
        : null,
    };
  }

  const record = recordValue(value);
  if (!record) return fallback(value);

  const money = formatMoneyValue(record);
  if (money !== null)
    return { text: money, inspectable: true, details: safeDetails(value) };

  const exact = formatNested(record.exact);
  if (exact !== null) return { text: exact, inspectable: false, details: null };

  const range = formatRange(record);
  if (range !== null) return { text: range, inspectable: false, details: null };

  const measurement = formatMeasurement(record);
  if (measurement !== null)
    return { text: measurement, inspectable: false, details: null };

  const list = record.items ?? record.values ?? record.list;
  if (Array.isArray(list)) return formatProposalValue(list);

  const named = namedText(record);
  if (named !== null) return { text: named, inspectable: false, details: null };

  return fallback(value);
}
