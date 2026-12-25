import type { CataloguePropertyFilter } from "$lib/catalogueFilters";

export type CatalogueSearchMode = "lexical" | "hybrid" | "semantic";
export type CatalogueSemanticSource = "description" | "image";
export type CatalogueSearchScope =
  "items" | "places" | "everything" | "photos" | "notes";

/** Records without a confirmed category: with none at all, or only a suggested one. */
export type CatalogueCategoryState = "none" | "suggested";

export interface CatalogueSearchPreferences {
  mode: CatalogueSearchMode;
  sources: CatalogueSemanticSource[];
}

export interface CatalogueSearchParameters {
  offset: number;
  mode: CatalogueSearchMode;
  sources: CatalogueSemanticSource[];
  query: string;
  kind: string;
  recordState: string;
  locationId: string;
  collectionId: string;
  categoryId: string;
  categoryState: CatalogueCategoryState | "";
  material: string;
  colour: string;
  condition: string;
  looseOnly: boolean;
  includeArchived: boolean;
  scope: CatalogueSearchScope;
  propertyFilters?: CataloguePropertyFilter[];
  tag?: string;
}

const semanticSources: CatalogueSemanticSource[] = ["description", "image"];

export function resolveCatalogueSearchPreferences(
  requestedMode: string | null,
  savedMode: string | null,
  requestedSources: string[],
  savedSources: string | null,
): CatalogueSearchPreferences {
  const configuredMode = requestedMode ?? savedMode;
  const mode: CatalogueSearchMode =
    configuredMode === "hybrid" || configuredMode === "semantic"
      ? configuredMode
      : "lexical";
  const configuredSources = requestedSources.length
    ? requestedSources
    : (savedSources?.split(",") ?? []);
  const sources = semanticSources.filter((source) =>
    configuredSources.includes(source),
  );
  return { mode, sources: sources.length ? sources : [...semanticSources] };
}

export function activeSemanticSources(
  includeDescription: boolean,
  includeImage: boolean,
): CatalogueSemanticSource[] {
  return [
    includeDescription ? "description" : null,
    includeImage ? "image" : null,
  ].filter((source): source is CatalogueSemanticSource => source !== null);
}

export function resolveCatalogueSearchScope(
  requestedScope: string | null,
): CatalogueSearchScope {
  if (
    requestedScope === "places" ||
    requestedScope === "everything" ||
    requestedScope === "photos" ||
    requestedScope === "notes"
  ) {
    return requestedScope;
  }
  return "items";
}

export function resolveCategoryState(
  value: string | null,
): CatalogueCategoryState | "" {
  return value === "none" || value === "suggested" ? value : "";
}

export function buildCatalogueSearchParams(
  input: CatalogueSearchParameters,
): URLSearchParams {
  const params = new URLSearchParams({
    limit: "48",
    offset: String(input.offset),
  });
  params.set("search_mode", input.mode);
  if (input.mode !== "lexical") {
    for (const source of input.sources)
      params.append("semantic_sources", source);
  }
  if (input.query.trim()) params.set("q", input.query.trim());
  if (input.kind) params.set("kind", input.kind);
  if (input.recordState) params.set("state", input.recordState);
  if (input.locationId) params.set("location_id", input.locationId);
  if (input.collectionId) params.set("collection_id", input.collectionId);
  if (input.categoryId) params.set("category_id", input.categoryId);
  if (input.categoryState) params.set("category_state", input.categoryState);
  if (input.material.trim()) params.set("material", input.material.trim());
  if (input.colour.trim()) params.set("colour", input.colour.trim());
  if (input.condition.trim()) params.set("condition", input.condition.trim());
  if (input.looseOnly) params.set("loose_only", "true");
  if (input.includeArchived || input.recordState === "archived")
    params.set("include_archived", "true");
  if (input.propertyFilters?.length)
    params.set("property_filters", JSON.stringify(input.propertyFilters));
  if (input.tag?.trim()) params.set("tag", input.tag.trim());
  params.set("scope", input.scope);
  return params;
}

/** Keep filter links complete while preserving unrelated navigation parameters. */
export function catalogueSearchUrl(url: URL, params: URLSearchParams): URL {
  const next = new URL(url);
  for (const key of [
    "q",
    "search_mode",
    "scope",
    "semantic_sources",
    "kind",
    "state",
    "location_id",
    "collection_id",
    "category_id",
    "category_state",
    "material",
    "colour",
    "condition",
    "loose_only",
    "include_archived",
    "property_filters",
    "tag",
    "focus",
    "loose",
    "offset",
    "limit",
  ]) {
    next.searchParams.delete(key);
    if (key !== "limit" && key !== "offset")
      for (const value of params.getAll(key))
        next.searchParams.append(key, value);
  }
  return next;
}

/**
 * The CSV of everything a search would list, without its paging. It matches words
 * only: matches by meaning are a ranking without an end, so there is no full set.
 */
export function recordsCsvUrl(
  params: URLSearchParams,
  properties: string[] | null,
): string {
  const query = new URLSearchParams(params);
  for (const key of ["limit", "offset", "search_mode", "semantic_sources"])
    query.delete(key);
  for (const key of properties ?? []) query.append("properties", key);
  return `/api/v1/export/records.csv?${query}`;
}

const wordsOf = (text: string) =>
  text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];

/**
 * Whether a result matches the words typed, or only has a title that resembles
 * them ("Ladder" for "lamp"). The server matches whole words, so a title with
 * longer forms of all of them ("Desk lamps") counts as a match here too. Numbers
 * have no longer forms ("Box 12" is not "box 1"), and quotes or an excluded word
 * ask for more than this can judge.
 */
export function matchesWords(
  result: { title: string | null; match_reasons: readonly string[] },
  query: string,
): boolean {
  const { match_reasons: reasons } = result;
  if (!reasons.length || reasons.some((reason) => reason !== "fuzzy_title"))
    return true;
  if (/"|(^|\s)-/.test(query)) return false;
  const title = wordsOf(result.title ?? "");
  const words = wordsOf(query);
  return (
    words.length > 0 &&
    words.every((word) =>
      title.some((part) =>
        /\p{N}/u.test(word) ? part === word : part.startsWith(word),
      ),
    )
  );
}
