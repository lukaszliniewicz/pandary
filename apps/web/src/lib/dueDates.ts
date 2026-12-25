import type { DueReason } from "$lib/api/types";
import { locale, t } from "$lib/i18n";

const MONTHS_PER_UNIT: Record<string, number> = { months: 1, years: 12 };
const DAYS_PER_UNIT: Record<string, number> = { days: 1, weeks: 7 };
const DAY_MS = 86_400_000;
const LAST_DATE = Date.UTC(9999, 11, 31);

const VALUE_TYPES: Record<string, string> = {
  service_interval: "number",
  last_serviced: "date",
  purchase_date: "date",
};

export const dueReasonLabels: Record<DueReason, string> = {
  warranty: t("Warranty ends"),
  expiry: t("Expires"),
  service: t("Service"),
  loan: t("Due back"),
};

/** Calendar dates are compared as UTC midnights, so clock changes never shift them. */
const parse = (date: string): Date => new Date(`${date}T00:00:00Z`);
const format = (date: Date): string => date.toISOString().slice(0, 10);

/** Today where the reader is, as YYYY-MM-DD. */
export function localToday(now = new Date()): string {
  return format(
    new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())),
  );
}

/** Adds an interval the way the server does: a month end stays a month end. */
export function addInterval(
  date: string,
  amount: number,
  unit: string,
): string | null {
  const start = parse(date);
  if (Number.isNaN(start.getTime()) || !Number.isInteger(amount) || amount < 1)
    return null;
  const within = (end: number) =>
    end <= LAST_DATE ? format(new Date(end)) : null;
  if (DAYS_PER_UNIT[unit])
    return within(start.getTime() + amount * DAYS_PER_UNIT[unit] * DAY_MS);
  if (!MONTHS_PER_UNIT[unit]) return null;
  const months = start.getUTCMonth() + amount * MONTHS_PER_UNIT[unit];
  const year = start.getUTCFullYear();
  const lastDay = new Date(Date.UTC(year, months + 1, 0)).getUTCDate();
  return within(Date.UTC(year, months, Math.min(start.getUTCDate(), lastDay)));
}

interface RecordedValue {
  key: string;
  value: unknown;
  unit?: string | null;
  review_state?: string;
}

interface Definition {
  key: string;
  value_type: string;
  retired_at?: string | null;
}

/** Still in use with the meaning expected here; a workspace can have its own. */
const inUse = (definitions: readonly Definition[], key: string) =>
  definitions.some(
    (item) =>
      item.key === key &&
      item.value_type === VALUE_TYPES[key] &&
      !item.retired_at,
  );

/** False when the workspace retired the property a service is recorded in. */
export const canRecordService = (definitions: readonly Definition[]) =>
  inUse(definitions, "last_serviced");

/**
 * When a record is next due for service, or null when it has no interval.
 * `on` is null while nothing says when the interval starts.
 */
export function nextService(
  attributes: readonly RecordedValue[],
  definitions: readonly Definition[],
): { on: string | null } | null {
  const confirmed = (key: string) =>
    inUse(definitions, key)
      ? attributes.find(
          (item) =>
            item.key === key &&
            (item.review_state === "accepted" ||
              item.review_state === "edited"),
        )
      : undefined;
  const interval = confirmed("service_interval");
  if (typeof interval?.value !== "number" || !interval.unit) return null;
  if (!DAYS_PER_UNIT[interval.unit] && !MONTHS_PER_UNIT[interval.unit])
    return null;
  const start = (confirmed("last_serviced") ?? confirmed("purchase_date"))
    ?.value;
  return {
    on:
      typeof start === "string"
        ? addInterval(start, interval.value, interval.unit)
        : null,
  };
}

/** "3 days overdue", "Today", "In 5 weeks". */
export function dueWhen(on: string, today: string): string {
  const days = Math.round(
    (parse(on).getTime() - parse(today).getTime()) / DAY_MS,
  );
  if (days === 0) return t("Today");
  if (days === 1) return t("Tomorrow");
  const ago = days < 0;
  const distance = Math.abs(days);
  if (distance < 14)
    return ago
      ? t("{days, plural, one {# day ago} other {# days ago}}", {
          days: distance,
        })
      : t("{days, plural, one {In # day} other {In # days}}", {
          days: distance,
        });
  if (distance < 60) {
    const weeks = Math.round(distance / 7);
    return ago
      ? t("{weeks, plural, one {# week ago} other {# weeks ago}}", { weeks })
      : t("{weeks, plural, one {In # week} other {In # weeks}}", { weeks });
  }
  if (distance < 730) {
    const months = Math.round(distance / 30.44);
    return ago
      ? t("{months, plural, one {# month ago} other {# months ago}}", {
          months,
        })
      : t("{months, plural, one {In # month} other {In # months}}", { months });
  }
  const years = Math.round(distance / 365.25);
  return ago
    ? t("{years, plural, one {# year ago} other {# years ago}}", { years })
    : t("{years, plural, one {In # year} other {In # years}}", { years });
}

export const longDate = (date: string): string =>
  parse(date).toLocaleDateString(locale(), {
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
