import type { MoneyKey, ValuedRecord, ValueSum } from "$lib/api/types";
import { locale, t } from "$lib/i18n";
import { kindName } from "$lib/i18n/builtInNames";

export const groupings = [
  {
    key: "place",
    label: t("Places"),
    rest: t("No place"),
    inside: t("Directly here"),
  },
  {
    key: "category",
    label: t("Categories"),
    rest: t("No category"),
    inside: t("No narrower category"),
  },
  {
    key: "collection",
    label: t("Collections"),
    rest: t("No collection"),
    inside: t("No other collection"),
  },
] as const;

export type ValueGrouping = (typeof groupings)[number]["key"];

/** What narrows the totals, in the words that Find's address uses too. */
export const scopeKeys = {
  place: "location_id",
  category: "category_id",
  collection: "collection_id",
} as const satisfies Record<ValueGrouping, string>;

/** Only the parameters that say which records are meant. */
export function valueScope(params: URLSearchParams): URLSearchParams {
  const scope = new URLSearchParams();
  for (const key of Object.values(scopeKeys)) {
    const value = params.get(key);
    if (value) scope.set(key, value);
  }
  return scope;
}

/** The same records, with one part of the scope set or left out. */
export function changeScope(
  scope: URLSearchParams,
  change: Partial<Record<(typeof scopeKeys)[ValueGrouping], string | null>>,
): URLSearchParams {
  const next = new URLSearchParams(scope);
  for (const [key, value] of Object.entries(change))
    if (value) next.set(key, value);
    else next.delete(key);
  return next;
}

export function groupingOf(params: URLSearchParams): ValueGrouping {
  return groupings.find(({ key }) => key === params.get("by"))?.key ?? "place";
}

/** The address of a page about these records, for instance `/values?by=category`. */
export function valuesPath<Path extends string>(
  path: Path,
  scope: URLSearchParams,
  more: Record<string, string> = {},
): Path | `${Path}?${string}` {
  const query = new URLSearchParams(scope);
  for (const [key, value] of Object.entries(more))
    if (value && !(key === "by" && value === "place")) query.set(key, value);
  return query.size ? `${path}?${query}` : path;
}

export function valuesCsvUrl(scope: URLSearchParams): string {
  return `/api/v1/export/records.csv?${valuesPath("", scope, { valued: "true" }).slice(1)}`;
}

/** 1234567.5 becomes 1,234,567.50. It works on the digits, so nothing is rounded. */
export function formatAmount(amount: string): string {
  const [whole, fraction = ""] = amount.split(".");
  return `${whole.replace(/\B(?=(?:\d{3})+$)/g, ",")}.${fraction.replace(/0+$/, "").padEnd(2, "0")}`;
}

/**
 * What somebody typed, as the server wants it: "1 200,50" is 1200.50. Null when it
 * is no amount, or could mean two: "1.200" is 1200 to some and 1.20 to others.
 */
export function typedAmount(text: string): string | null {
  const digits = text.replace(/[\s\u00a0\u202f']/g, "").replace(",", ".");
  return /^\d{1,12}(\.\d{1,2})?$/.test(digits)
    ? digits.replace(/^0+(?=\d)/, "")
    : null;
}

/**
 * The sum of the given records, for the printed list. It counts in
 * ten-thousandths, the smallest part an amount can have, so it stays exact. The
 * currencies come in the order of the total.
 */
export function sumOf(
  records: ValuedRecord[],
  key: MoneyKey,
  total: ValueSum,
): ValueSum {
  const sums = new Map<string, bigint>();
  const values = records.flatMap((record) => record[key] ?? []);
  const place = (currency: string) =>
    total.amounts.findIndex((entry) => entry.currency === currency);
  for (const { amount, currency } of values) {
    const [whole, fraction = ""] = amount.split(".");
    sums.set(
      currency,
      (sums.get(currency) ?? 0n) + BigInt(whole + fraction.padEnd(4, "0")),
    );
  }
  return {
    amounts: [...sums]
      .sort(([left], [right]) => place(left) - place(right))
      .map(([currency, parts]) => {
        const digits = parts.toString().padStart(5, "0");
        const fraction = digits.slice(-4).replace(/0+$/, "");
        return {
          currency,
          amount: digits.slice(0, -4) + (fraction && `.${fraction}`),
        };
      }),
    records: values.length,
    estimates: values.filter(({ basis }) => basis === "estimate").length,
  };
}

export function placeLine(record: Pick<ValuedRecord, "place">): string {
  return record.place.map((name) => name || t("Unnamed place")).join(" › ");
}

export function recordName(
  record: Pick<ValuedRecord, "name" | "kind_name">,
): string {
  return (
    record.name || t("Unnamed ({kind})", { kind: kindName(record.kind_name) })
  );
}

/** Bigger first by the given currency, then by any other the two have. */
export function compareAmounts(
  left: ValueSum,
  right: ValueSum,
  currency: string | undefined,
): number {
  const of = (sum: ValueSum) =>
    Number(
      (
        sum.amounts.find((entry) => entry.currency === currency) ?? {
          amount: "-1",
        }
      ).amount,
    );
  return of(right) - of(left) || right.records - left.records;
}

/** The records of each place, in the order of the places' names; loose ones last. */
export function byPlace(
  records: ValuedRecord[],
): { name: string; records: ValuedRecord[] }[] {
  const places = new Map<string, ValuedRecord[]>();
  for (const record of records) {
    const name = placeLine(record);
    const inside = places.get(name);
    if (inside) inside.push(record);
    else places.set(name, [record]);
  }
  const loose = places.get("");
  places.delete("");
  return [
    ...[...places]
      .map(([name, inside]) => ({ name, records: inside }))
      .sort((left, right) =>
        left.name.localeCompare(right.name, locale(), { numeric: true }),
      ),
    ...(loose ? [{ name: t("Loose / unassigned"), records: loose }] : []),
  ];
}
