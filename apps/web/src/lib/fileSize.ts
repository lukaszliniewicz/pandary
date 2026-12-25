import { locale, t } from "$lib/i18n";

/** A size people can compare with their free disk space: 2.5 GB, 740 kB. */
export function fileSize(bytes: number): string {
  let value = Math.max(0, bytes);
  let unit = 0;
  // 999.5 kB would round to "1000 kB", so it already counts as the next unit.
  while (value >= 999.5 && unit < 4) {
    value /= 1000;
    unit += 1;
  }
  if (unit === 0)
    return t("{bytes, plural, one {# byte} other {# bytes}}", {
      bytes: value,
    });
  const digits = value < 9.95 ? 1 : 0;
  const size = value.toLocaleString(locale(), {
    maximumFractionDigits: digits,
  });
  if (unit === 1) return t("{size} kB", { size });
  if (unit === 2) return t("{size} MB", { size });
  if (unit === 3) return t("{size} GB", { size });
  return t("{size} TB", { size });
}
