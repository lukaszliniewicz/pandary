import type { AttributeDefinition } from "$lib/api/types";
import { isMoneyDefinition } from "$lib/money";
import { locale, t } from "$lib/i18n";
import { propertyName } from "$lib/i18n/builtInNames";

interface RecordsImportColumn {
  index: number;
  heading: string;
  samples: string[];
  target: string | null;
}

/** What the server made of a CSV file before anything was matched. */
export interface RecordsImportInspection {
  encoding: string;
  delimiter: string;
  decimal_comma: boolean;
  row_count: number;
  columns: RecordsImportColumn[];
}

interface RecordsImportIssue {
  /** As a spreadsheet numbers it: the header is row 1. */
  row: number;
  level: "error" | "warning" | "info";
  column: string | null;
  message: string;
}

/** What an import would do, or did. */
export interface RecordsImportReport {
  dry_run: boolean;
  applied: boolean;
  rows: number;
  created: number;
  existing: number;
  deleted: number;
  failed: number;
  warnings: number;
  new_places: string[];
  new_categories: string[];
  new_collections: string[];
  new_tags: string[];
  issues: RecordsImportIssue[];
  issues_truncated: boolean;
}

export interface RecordsImportOptions {
  encoding: string;
  delimiter: string;
  decimal_comma: boolean;
  columns: Record<number, string>;
  create_places: boolean;
  create_categories: boolean;
  create_collections: boolean;
  tag_all: string | null;
}

export interface TargetGroup {
  label: string;
  targets: { value: string; label: string }[];
}

const RECORD_TARGETS: TargetGroup = {
  label: t("Record"),
  targets: [
    { value: "name", label: t("Name") },
    { value: "description", label: t("Description") },
    { value: "kind", label: t("Kind") },
    { value: "place", label: t("Place") },
    { value: "category", label: t("Category") },
    { value: "tags", label: t("Tags") },
    { value: "collections", label: t("Collections") },
    { value: "code", label: t("Code") },
    { value: "id", label: t("ID from the list") },
  ],
};

/** Everything a column can go into. Only text-like values and prices fit in a cell. */
export function importTargets(
  definitions: AttributeDefinition[],
): TargetGroup[] {
  const properties: TargetGroup["targets"] = [];
  const units: TargetGroup["targets"] = [];
  for (const definition of [...definitions].sort((a, b) =>
    a.display_name.localeCompare(b.display_name, locale()),
  )) {
    if (definition.retired_at !== null) continue;
    const money = isMoneyDefinition(
      definition.key,
      definition.value_type,
      definition.value_schema,
    );
    if (definition.value_type === "json" && !money) continue;
    const name = propertyName(definition.display_name);
    properties.push({
      value: `property:${definition.key}`,
      label: name,
    });
    if (money || definition.value_type === "number")
      units.push({
        value: `unit:${definition.key}`,
        label: money
          ? t("{property} currency", { property: name })
          : t("{property} unit", { property: name }),
      });
  }
  return [
    RECORD_TARGETS,
    { label: t("Properties"), targets: properties },
    { label: t("Units and currencies"), targets: units },
  ].filter((group) => group.targets.length > 0);
}

/** A tag of its own for each import, so that one can be deleted without another. */
export function importTag(now = new Date()): string {
  // Swedish local time reads 2026-12-22 19:45:12.
  return `imported ${now.toLocaleString("sv-SE")}`;
}

/** The report inside a refusal, when the server checked the rows and found errors. */
export function reportFromRefusal(detail: unknown): RecordsImportReport | null {
  const body =
    detail && typeof detail === "object" && "detail" in detail
      ? detail.detail
      : detail;
  return body && typeof body === "object" && "issues" in body
    ? (body as RecordsImportReport)
    : null;
}
