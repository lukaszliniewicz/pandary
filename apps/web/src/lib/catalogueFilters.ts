import type { AttributeDefinition, LocationTree } from "$lib/api/types";
import { propertyDefaultUnit } from "$lib/attributeDefinitions";
import { recordTitle } from "$lib/recordTitle";
import { locale, t } from "$lib/i18n";

export type PropertyFilterOperator = "eq" | "contains" | "gte" | "lte";
export interface CataloguePropertyFilter {
  key: string;
  operator: PropertyFilterOperator;
  value: string | number | boolean;
  unit?: string;
}
export interface PropertyFilterDraft {
  id: string;
  key: string;
  operator: PropertyFilterOperator;
  value: string;
  originalValue?: string | number | boolean;
  unit?: string;
}
export interface FilterValueResponse {
  field: "property" | "tag";
  key: string | null;
  suggestions: Array<{ value: string; count: number }>;
  has_more: boolean;
}

export function filterOperators(
  definition: AttributeDefinition,
): PropertyFilterOperator[] {
  if (definition.value_type === "boolean") return ["eq"];
  if (["number", "date"].includes(definition.value_type))
    return ["gte", "lte", "eq"];
  return ["contains", "eq"];
}

export function offeredFilterDefinitions(
  definitions: AttributeDefinition[],
  kind: string,
): AttributeDefinition[] {
  const current = new Map<string, AttributeDefinition>();
  for (const definition of definitions) {
    if (definition.retired_at !== null) continue;
    const prior = current.get(definition.key);
    if (!prior || definition.revision > prior.revision)
      current.set(definition.key, definition);
  }
  return [...current.values()]
    .filter(
      (definition) =>
        definition.facetable &&
        ["text", "identifier", "enum", "number", "boolean", "date"].includes(
          definition.value_type,
        ) &&
        (!kind || definition.applicable_kind_keys.includes(kind)),
    )
    .sort(
      (a, b) =>
        b.display_priority - a.display_priority ||
        a.display_name.localeCompare(b.display_name, locale()),
    );
}

export function parsePropertyFilters(
  value: string | null,
): PropertyFilterDraft[] {
  if (!value) return [];
  if (value.length > 8192)
    throw new Error(t("The saved property filters are too long."));
  const rows: unknown = JSON.parse(value);
  if (!Array.isArray(rows) || rows.length > 12)
    throw new Error(t("The saved property filters are invalid."));
  const seen = new Set<string>();
  return rows.map((row: unknown, index) => {
    if (!row || typeof row !== "object" || Array.isArray(row))
      throw new Error(t("The saved property filters are invalid."));
    const record = row as Record<string, unknown>;
    const { key, operator, value } = record;
    if (
      Object.keys(record).some(
        (key) => !["key", "operator", "value", "unit"].includes(key),
      ) ||
      typeof key !== "string" ||
      !/^[a-z0-9][a-z0-9_-]{0,79}$/.test(key) ||
      !["eq", "contains", "gte", "lte"].includes(String(operator)) ||
      !["string", "number", "boolean"].includes(typeof value) ||
      (typeof value === "string" && (!value.trim() || value.length > 200)) ||
      (typeof value === "number" && !Number.isFinite(value)) ||
      (record.unit !== undefined &&
        (typeof record.unit !== "string" ||
          !record.unit.trim() ||
          record.unit.length > 40)) ||
      seen.has(`${key}:${String(operator)}`)
    )
      throw new Error(t("The saved property filters are invalid."));
    seen.add(`${key}:${String(operator)}`);
    return {
      id: `saved-${index}`,
      key,
      operator: operator as PropertyFilterOperator,
      value: String(value),
      originalValue: value as string | number | boolean,
      ...(typeof record.unit === "string" ? { unit: record.unit } : {}),
    };
  });
}

export function propertyFilterValues(
  drafts: PropertyFilterDraft[],
  definitions: AttributeDefinition[],
): CataloguePropertyFilter[] {
  return drafts
    .filter((draft) => draft.value.trim())
    .map((draft) => {
      const definition = definitions.find((entry) => entry.key === draft.key);
      const value = draft.value.trim();
      return {
        key: draft.key,
        operator: draft.operator,
        ...(draft.unit || (definition && propertyDefaultUnit(definition))
          ? { unit: draft.unit || propertyDefaultUnit(definition!) }
          : {}),
        value:
          draft.originalValue !== undefined &&
          String(draft.originalValue) === draft.value
            ? draft.originalValue
            : definition?.value_type === "number"
              ? Number(value)
              : definition?.value_type === "boolean"
                ? value === "true"
                : value,
      };
    });
}

export function locationFilterOptions(nodes: LocationTree["nodes"]) {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  return nodes
    .map((node) => {
      const parts: string[] = [];
      const seen = new Set<string>();
      let current: typeof node | undefined = node;
      while (current && !seen.has(current.id)) {
        seen.add(current.id);
        parts.unshift(recordTitle(current.name, current.kind.display_name));
        current = current.parent_id ? byId.get(current.parent_id) : undefined;
      }
      return { id: node.id, label: parts.join(" / ") };
    })
    .sort((a, b) => a.label.localeCompare(b.label, locale()));
}
