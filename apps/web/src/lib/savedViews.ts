import type { CataloguePropertyFilter } from "$lib/catalogueFilters";
import { listed, locale, t } from "$lib/i18n";
import { categoryName, kindName, propertyName } from "$lib/i18n/builtInNames";

/** The filters a saved view stores, named as in the catalogue's own address. */
export interface SavedViewQuery {
  q?: string;
  search_mode?: string;
  semantic_sources?: string[];
  scope?: string;
  kind?: string;
  state?: string;
  location_id?: string;
  collection_id?: string;
  category_id?: string;
  category_state?: string;
  material?: string;
  colour?: string;
  condition?: string;
  tag?: string;
  loose_only?: boolean;
  include_archived?: boolean;
  property_filters?: CataloguePropertyFilter[];
}

/** Something a view filters by that is gone or no longer in use. */
export interface SavedViewMissing {
  field:
    | "category_id"
    | "collection_id"
    | "location_id"
    | "kind"
    | "property_filters";
  key: string | null;
  label: string | null;
}

export interface SavedView {
  id: string;
  name: string;
  query: SavedViewQuery;
  revision: number;
  missing: SavedViewMissing[];
  created_at: string;
  updated_at: string;
}

const LISTS = new Set(["semantic_sources"]);
const FLAGS = new Set(["loose_only", "include_archived"]);

/** What to store for a search, from the parameters that search sends. */
export function savedViewQuery(params: URLSearchParams): SavedViewQuery {
  const query: Record<string, unknown> = {};
  for (const key of new Set(params.keys())) {
    if (key === "limit" || key === "offset") continue;
    const value = params.get(key)!;
    if (key === "property_filters") query[key] = JSON.parse(value);
    else if (LISTS.has(key)) query[key] = params.getAll(key);
    else if (FLAGS.has(key)) query[key] = value === "true";
    else query[key] = value;
  }
  return query;
}

/** The address parameters that open a view. */
export function savedViewParams(query: SavedViewQuery): URLSearchParams {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "property_filters") params.set(key, JSON.stringify(value));
    else if (Array.isArray(value))
      for (const item of value) params.append(key, String(item));
    else params.set(key, String(value));
  }
  return params;
}

function canonical(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(canonical);
  if (value && typeof value === "object")
    return Object.fromEntries(
      Object.entries(value)
        .filter(
          ([, item]) =>
            item !== undefined &&
            item !== null &&
            item !== false &&
            item !== "" &&
            !(Array.isArray(item) && !item.length),
        )
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([key, item]) => [key, canonical(item)]),
    );
  return value;
}

/** Whether two searches are the same, however their fields are ordered. */
export function sameSearch(a: SavedViewQuery, b: SavedViewQuery): boolean {
  // A property filter may well ask for "no", so its `false` has to count.
  const text = ({ property_filters, ...rest }: SavedViewQuery) =>
    JSON.stringify([
      canonical(rest),
      (property_filters ?? []).map(({ key, operator, value, unit }) => [
        key,
        operator,
        value,
        unit ?? null,
      ]),
    ]);
  return text(a) === text(b);
}

/** "The category “Books” and a place" */
export function missingText(missing: readonly SavedViewMissing[]): string {
  const parts = missing.map(({ field, key, label }) => {
    const name = label ?? key;
    switch (field) {
      case "category_id":
        return name
          ? t("the category “{name}”", { name: categoryName(name) })
          : t("a category");
      case "collection_id":
        return name
          ? t("the collection “{name}”", { name })
          : t("a collection");
      case "location_id":
        return name ? t("the place “{name}”", { name }) : t("a place");
      case "kind":
        return name
          ? t("the kind “{name}”", { name: kindName(name) })
          : t("a kind");
      case "property_filters":
        return name
          ? t("the property “{name}”", { name: propertyName(name) })
          : t("a property");
    }
  });
  const text = parts.length > 1 ? listed(parts) : (parts[0] ?? "");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function byName(a: SavedView, b: SavedView): number {
  return a.name.localeCompare(b.name, locale());
}
