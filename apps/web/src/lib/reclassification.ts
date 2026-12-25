import type { NodeReclassificationView } from "$lib/api/types";
import { t } from "$lib/i18n";
import { categoryName, propertyName } from "$lib/i18n/builtInNames";

type ReclassificationDiffState = "added" | "changed" | "unchanged" | "omitted";

interface ReclassificationDiffEntry {
  scope: "field" | "attribute" | "taxonomy" | "tag";
  key: string;
  label: string;
  before: unknown;
  candidate: unknown;
  state: ReclassificationDiffState;
}

export interface ReclassificationDiff {
  fields: ReclassificationDiffEntry[];
  attributes: ReclassificationDiffEntry[];
  taxonomy: ReclassificationDiffEntry;
  tags: ReclassificationDiffEntry;
}

type JsonRecord = Record<string, unknown>;

const hasOwn = (value: JsonRecord, key: string): boolean =>
  Object.prototype.hasOwnProperty.call(value, key);

function record(value: unknown): JsonRecord {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as JsonRecord)
    : {};
}

function list(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function unwrapped(value: unknown): unknown {
  const valueRecord = record(value);
  return hasOwn(valueRecord, "value") ? valueRecord.value : value;
}

function stable(value: unknown): string {
  return JSON.stringify(value ?? null);
}

function diffState(
  before: unknown,
  candidate: unknown,
  present: boolean,
): ReclassificationDiffState {
  if (!present) return "omitted";
  if (stable(before) === stable(candidate)) return "unchanged";
  if (before === null || before === undefined || before === "") return "added";
  return "changed";
}

function keyValueEntries(
  value: unknown,
  keyName: string,
): Map<string, unknown> {
  const entries = new Map<string, unknown>();
  for (const item of list(value)) {
    const itemRecord = record(item);
    const key = itemRecord[keyName];
    if (typeof key === "string" && key)
      entries.set(key, unwrapped(itemRecord.value));
  }
  return entries;
}

function baselineFields(snapshot: JsonRecord): Map<string, unknown> {
  const values = keyValueEntries(snapshot.fields, "key");
  const node = record(snapshot.node);
  if (hasOwn(node, "provisional_name"))
    values.set("title", node.provisional_name);
  if (hasOwn(node, "description")) values.set("description", node.description);
  return values;
}

function candidateFields(candidate: JsonRecord): Map<string, unknown> {
  const values = new Map<string, unknown>();
  for (const [key, value] of Object.entries(
    record(candidate.proposed_values),
  )) {
    if (!["attributes", "taxonomy_paths", "tags"].includes(key))
      values.set(key, unwrapped(value));
  }
  return values;
}

function presentStrings(candidate: JsonRecord, key: string): Set<string> {
  return new Set(
    list(record(candidate.present)[key]).filter(
      (value): value is string => typeof value === "string" && Boolean(value),
    ),
  );
}

function presentList(candidate: JsonRecord, key: string): boolean {
  return Array.isArray(record(candidate.present)[key]);
}

function taxonomyValues(value: unknown): string[] {
  return list(value)
    .map((item) => {
      const path = Array.isArray(item) ? item : record(item).path;
      return Array.isArray(path)
        ? path
            .filter(
              (part): part is string =>
                typeof part === "string" && Boolean(part),
            )
            .map(categoryName)
            .join(" › ")
        : typeof path === "string"
          ? path
          : "";
    })
    .filter(Boolean);
}

function baselineTaxonomy(snapshot: JsonRecord): string[] {
  return list(snapshot.taxonomy)
    .map((item) => {
      const itemRecord = record(item);
      return typeof itemRecord.display_name === "string"
        ? categoryName(itemRecord.display_name)
        : typeof itemRecord.stable_key === "string"
          ? categoryName(itemRecord.stable_key)
          : "";
    })
    .filter(Boolean);
}

function tags(value: unknown): string[] {
  return list(value)
    .map((item) => (typeof item === "string" ? item : record(item).name))
    .filter(
      (item): item is string => typeof item === "string" && Boolean(item),
    );
}

const FIELD_LABELS: Record<string, string> = {
  title: t("Title"),
  description: t("Description"),
  search_description: t("Search description"),
};

function prettyLabel(key: string): string {
  return (
    FIELD_LABELS[key] ??
    key.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase())
  );
}

function attributeLabel(key: string): string {
  return FIELD_LABELS[key] ?? propertyName(prettyLabel(key));
}

/**
 * Normalise snapshots for rendering only. It intentionally never creates a removal
 * from a missing candidate value: that is a correction model's “not addressed”.
 */
export function reclassificationDiff(
  reclassification: Pick<
    NodeReclassificationView,
    "baseline_snapshot" | "candidate_snapshot"
  >,
): ReclassificationDiff {
  const baseline = record(reclassification.baseline_snapshot);
  const candidate = record(reclassification.candidate_snapshot);
  const beforeFields = baselineFields(baseline);
  const nextFields = candidateFields(candidate);
  const presentFieldKeys = presentStrings(candidate, "field_keys");
  const fieldKeys = new Set([
    "title",
    "description",
    "search_description",
    ...beforeFields.keys(),
    ...nextFields.keys(),
  ]);
  const fields = [...fieldKeys].sort().flatMap((key) => {
    const present = presentFieldKeys.has(key);
    const before = beforeFields.get(key) ?? null;
    const next =
      present && nextFields.has(key) ? (nextFields.get(key) ?? null) : before;
    if (!present && (before === null || before === undefined || before === ""))
      return [];
    return [
      {
        scope: "field" as const,
        key,
        label: prettyLabel(key),
        before,
        candidate: next,
        state: diffState(before, next, present),
      },
    ];
  });

  const beforeAttributes = keyValueEntries(baseline.attributes, "key");
  const proposedValues = record(candidate.proposed_values);
  const nextAttributes = keyValueEntries(proposedValues.attributes, "key");
  const presentAttributeKeys = presentStrings(candidate, "attribute_keys");
  const attributeKeys = new Set([
    ...beforeAttributes.keys(),
    ...nextAttributes.keys(),
  ]);
  const attributes = [...attributeKeys].sort().map((key) => {
    const present = presentAttributeKeys.has(key);
    const before = beforeAttributes.get(key) ?? null;
    const next =
      present && nextAttributes.has(key)
        ? (nextAttributes.get(key) ?? null)
        : before;
    return {
      scope: "attribute" as const,
      key,
      label: attributeLabel(key),
      before,
      candidate: next,
      state: diffState(before, next, present),
    };
  });

  const beforeTaxonomy = baselineTaxonomy(baseline);
  const taxonomyPresent = presentList(candidate, "taxonomy_paths");
  const nextTaxonomy = taxonomyPresent
    ? taxonomyValues(proposedValues.taxonomy_paths)
    : beforeTaxonomy;
  const beforeTags = tags(baseline.tags);
  const tagsPresent = presentList(candidate, "tag_names");
  const nextTags = tagsPresent ? tags(proposedValues.tags) : beforeTags;

  return {
    fields,
    attributes,
    taxonomy: {
      scope: "taxonomy",
      key: "taxonomy_paths",
      label: t("Classification"),
      before: beforeTaxonomy,
      candidate: nextTaxonomy,
      state: diffState(beforeTaxonomy, nextTaxonomy, taxonomyPresent),
    },
    tags: {
      scope: "tag",
      key: "tags",
      label: t("Tags"),
      before: beforeTags,
      candidate: nextTags,
      state: diffState(beforeTags, nextTags, tagsPresent),
    },
  };
}

export function correctionValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return t("None");
  if (Array.isArray(value)) return value.length ? value.join(", ") : t("None");
  if (
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  ) {
    return String(value);
  }
  return JSON.stringify(value);
}
