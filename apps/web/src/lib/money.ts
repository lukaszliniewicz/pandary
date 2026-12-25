import { t } from "$lib/i18n";

/** Exact decimal strings avoid turning a stored price into a floating-point approximation. */
export interface MoneyValue {
  amount: string;
  currency: string;
  basis: "user_provided" | "evidence" | "estimate";
  as_of?: string;
  notes?: string;
}

const moneyAmountPattern = /^(0|[1-9][0-9]{0,11})(\.[0-9]{1,4})?$/;

function object(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

export function isMoneyDefinition(
  key: string,
  valueType: string,
  schema: Record<string, unknown>,
): boolean {
  const properties = object(schema.properties);
  return (
    ["purchase_price", "resale_value"].includes(key) &&
    valueType === "json" &&
    schema.type === "object" &&
    object(properties?.amount)?.type === "string" &&
    object(properties?.currency)?.type === "string" &&
    Array.isArray(schema.required) &&
    ["amount", "currency", "basis"].every((field) =>
      (schema.required as unknown[]).includes(field),
    )
  );
}

function validDate(value: string): boolean {
  if (!/^(?!0000)[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(value)) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return (
    Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value
  );
}

export function parseMoneyDraft(raw: string, allowEstimate = true): MoneyValue {
  let value: Record<string, unknown> | null;
  try {
    value = object(JSON.parse(raw));
  } catch {
    throw new Error(t("Enter an amount and its currency."));
  }
  if (
    !value ||
    Object.keys(value).some(
      (key) => !["amount", "currency", "basis", "as_of", "notes"].includes(key),
    )
  )
    throw new Error(t("Enter an amount and its currency."));
  if (
    typeof value.amount !== "string" ||
    value.amount.length > 17 ||
    /[\r\n]/.test(value.amount) ||
    !moneyAmountPattern.test(value.amount)
  )
    throw new Error(
      t("Use an amount such as 249.99, with up to four decimal places."),
    );
  if (
    typeof value.currency !== "string" ||
    value.currency.length !== 3 ||
    !/^[A-Z]{3}$/.test(value.currency)
  )
    throw new Error(
      t("Enter a three-letter currency code, such as PLN or EUR."),
    );
  if (
    typeof value.basis !== "string" ||
    ![
      "user_provided",
      "evidence",
      ...(allowEstimate ? ["estimate"] : []),
    ].includes(value.basis)
  )
    throw new Error(t("Choose how this value was obtained."));
  if (
    value.as_of !== undefined &&
    (typeof value.as_of !== "string" || !validDate(value.as_of))
  )
    throw new Error(t("Choose a valid value date."));
  if (
    value.notes !== undefined &&
    (typeof value.notes !== "string" || value.notes.length > 1000)
  )
    throw new Error(t("Keep value notes within 1,000 characters."));
  return value as unknown as MoneyValue;
}

export function moneyFields(raw: string): Record<string, string> {
  let value: Record<string, unknown> | null = null;
  try {
    value = object(JSON.parse(raw));
  } catch {
    // An unset value starts with empty controls rather than a JSON editor.
  }
  return Object.fromEntries(
    ["amount", "currency", "basis", "as_of", "notes"].map((key) => [
      key,
      typeof value?.[key] === "string"
        ? value[key]
        : key === "basis"
          ? "user_provided"
          : "",
    ]),
  );
}

export function formatMoneyValue(value: unknown): string | null {
  const record = object(value);
  if (!record || !("currency" in record) || !("basis" in record)) return null;
  let money: MoneyValue;
  try {
    money = parseMoneyDraft(JSON.stringify(record));
  } catch {
    return null;
  }
  const basis = {
    user_provided: t("User-provided"),
    evidence: t("From evidence"),
    estimate: t("Estimate"),
  }[money.basis];
  return `${money.amount} ${money.currency} · ${basis}${money.as_of ? ` · ${money.as_of}` : ""}`;
}
