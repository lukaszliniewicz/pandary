import type {
  AttributeDefinition,
  AttributeValueType,
  EditableAttributeValueType,
} from "$lib/api/types";
import { isMoneyDefinition, parseMoneyDraft } from "$lib/money";
import { locale, t } from "$lib/i18n";

export type PropertyDraft = {
  stableKey: string;
  displayName: string;
  valueType: AttributeValueType;
  enumOptions: string;
  minimum: string | number | undefined;
  maximum: string | number | undefined;
  integer: boolean;
  units: string;
  defaultUnit: string;
  facetable: boolean;
  searchable: boolean;
  displayPriority: string | number | undefined;
  searchWeight: string | number | undefined;
  kindKeys: string[];
};

export const editablePropertyValueTypes: Array<{
  value: EditableAttributeValueType;
  label: string;
}> = [
  { value: "text", label: t("Text") },
  { value: "number", label: t("Number") },
  { value: "boolean", label: t("Yes / no") },
  { value: "enum", label: t("Choice list") },
  { value: "date", label: t("Date") },
  { value: "identifier", label: t("Identifier") },
];

export function groupAttributeDefinitions(
  definitions: readonly AttributeDefinition[],
) {
  const groups = new Map<string, AttributeDefinition[]>();
  for (const definition of definitions) {
    const revisions = groups.get(definition.key);
    if (revisions) revisions.push(definition);
    else groups.set(definition.key, [definition]);
  }
  return Array.from(groups.entries())
    .map(([key, revisions]) => {
      revisions.sort((left, right) => right.revision - left.revision);
      return {
        key,
        revisions,
        active:
          revisions.find((revision) => revision.retired_at === null) ?? null,
      };
    })
    .sort((left, right) =>
      (left.active?.display_name ?? left.key).localeCompare(
        right.active?.display_name ?? right.key,
        locale(),
      ),
    );
}

export function propertyDraftFor(
  definition: AttributeDefinition | null,
): PropertyDraft {
  if (!definition)
    return {
      stableKey: "",
      displayName: "",
      valueType: "text",
      enumOptions: "",
      minimum: "",
      maximum: "",
      integer: false,
      units: "",
      defaultUnit: "",
      facetable: false,
      searchable: true,
      displayPriority: "0",
      searchWeight: "1",
      kindKeys: [],
    };
  const schema = definition.value_schema;
  const options = Array.isArray(schema.enum)
    ? schema.enum.filter((value): value is string => typeof value === "string")
    : [];
  return {
    stableKey: definition.key,
    displayName: definition.display_name,
    valueType: definition.value_type,
    enumOptions: options.join("\n"),
    minimum: typeof schema.minimum === "number" ? String(schema.minimum) : "",
    maximum: typeof schema.maximum === "number" ? String(schema.maximum) : "",
    integer: schema.integer === true,
    units: propertyUnits(definition).join("\n"),
    defaultUnit:
      typeof schema.default_unit === "string" ? schema.default_unit : "",
    facetable: definition.facetable,
    searchable: definition.searchable,
    displayPriority: String(definition.display_priority),
    searchWeight: String(definition.search_weight),
    kindKeys: [...definition.applicable_kind_keys],
  };
}

function valueSchema(draft: PropertyDraft): Record<string, unknown> {
  if (draft.valueType === "enum")
    return {
      enum: draft.enumOptions
        .split("\n")
        .map((value) => value.trim())
        .filter(Boolean),
    };
  if (draft.valueType === "number") {
    const schema: Record<string, unknown> = { integer: draft.integer };
    if (draft.minimum !== undefined && String(draft.minimum).trim())
      schema.minimum = Number(draft.minimum);
    if (draft.maximum !== undefined && String(draft.maximum).trim())
      schema.maximum = Number(draft.maximum);
    const units = draft.units
      .split("\n")
      .map((unit) => unit.trim())
      .filter(Boolean);
    if (units.length) schema.units = units;
    if (draft.defaultUnit.trim())
      schema.default_unit = draft.defaultUnit.trim();
    return schema;
  }
  return {};
}

export function propertyUnits(definition: AttributeDefinition): string[] {
  const units = definition.value_schema.units;
  return Array.isArray(units)
    ? units.filter(
        (unit): unit is string => typeof unit === "string" && Boolean(unit),
      )
    : [];
}

export function propertyDefaultUnit(definition: AttributeDefinition): string {
  const value = definition.value_schema.default_unit;
  return typeof value === "string"
    ? value
    : (propertyUnits(definition)[0] ?? "");
}

/** The value a person typed or chose for a property, as the server stores it. */
export function attributeValue(
  definition: AttributeDefinition,
  draftValue: unknown,
): unknown {
  const normalized = attributeDraftText(draftValue);
  if (
    isMoneyDefinition(
      definition.key,
      definition.value_type,
      definition.value_schema,
    )
  ) {
    return parseMoneyDraft(normalized, definition.key === "resale_value");
  }
  if (definition.value_type === "number") return Number(normalized);
  if (definition.value_type === "boolean") return normalized === "true";
  return normalized;
}

export function attributeDraftText(value: unknown): string {
  return value === undefined || value === null ? "" : String(value).trim();
}

export function attributeIsEditable(definition: AttributeDefinition): boolean {
  return (
    isMoneyDefinition(
      definition.key,
      definition.value_type,
      definition.value_schema,
    ) ||
    ["text", "number", "boolean", "enum", "date", "identifier"].includes(
      definition.value_type,
    )
  );
}

/** Snapshot the body and selected revision before a write can yield. */
export function propertyWriteRequest(
  draft: PropertyDraft,
  editing: AttributeDefinition | null,
) {
  const shared = {
    display_name: draft.displayName.trim(),
    ...(!editing ||
    editablePropertyValueTypes.some((entry) => entry.value === draft.valueType)
      ? { value_schema: valueSchema(draft) }
      : {}),
    facetable: draft.facetable,
    searchable: draft.searchable,
    display_priority: Number(draft.displayPriority),
    search_weight: Number(draft.searchWeight),
    applicable_kind_keys: [...draft.kindKeys],
  };
  return editing
    ? {
        path: `/metadata/attribute-definitions/${editing.id}/revisions`,
        json: { expected_revision: editing.revision, ...shared },
      }
    : {
        path: "/metadata/attribute-definitions",
        json: {
          stable_key: draft.stableKey.trim(),
          value_type: draft.valueType,
          ...shared,
        },
      };
}
