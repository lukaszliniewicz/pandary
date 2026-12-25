import type { AttributeDefinition } from "$lib/api/types";
import { locale } from "$lib/i18n";

interface CategoryProperty {
  definition_id: string;
  key: string;
  display_name: string;
  importance: number;
  inherited: boolean;
  from_category_id: string;
}

export interface CategoryProperties {
  category_id: string;
  category_revision: number;
  properties: CategoryProperty[];
}

export interface CategoryPropertyDraft {
  definitionId: string;
  inherited: boolean;
}

export function categoryPropertyRequest(
  revision: number,
  operationId: string,
  drafts: readonly CategoryPropertyDraft[],
) {
  return {
    expected_revision: revision,
    operation_id: operationId,
    properties: drafts.map((row, index) => ({
      definition_id: row.definitionId,
      importance: 1000 - index,
      inherited: row.inherited,
    })),
  };
}

export function suggestedDefinitions(
  definitions: readonly AttributeDefinition[],
  keys: ReadonlySet<string>,
): AttributeDefinition[] {
  const order = new Map([...keys].map((key, index) => [key, index]));
  return [...definitions].sort(
    (left, right) =>
      (order.get(left.key) ?? Infinity) - (order.get(right.key) ?? Infinity) ||
      right.display_priority - left.display_priority ||
      left.display_name.localeCompare(right.display_name, locale()),
  );
}
