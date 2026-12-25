import type { Collection, NodeCollection } from "$lib/api/types";
import { locale } from "$lib/i18n";

export type SelectableCollection =
  Collection | (NodeCollection & { member_count: number });

export function canonicalIds(values: string[]): string[] {
  return [...new Set(values)].sort();
}

export function activeIds(values: NodeCollection[]): string[] {
  return canonicalIds(
    values.filter((item) => !item.archived_at).map((item) => item.id),
  );
}

export function selectableCollections(
  available: Collection[],
  accepted: NodeCollection[],
): SelectableCollection[] {
  const values = new Map<string, SelectableCollection>(
    available.map((item) => [item.id, item]),
  );
  for (const item of accepted) {
    if (!item.archived_at && !values.has(item.id))
      values.set(item.id, { ...item, member_count: 0 });
  }
  return [...values.values()].sort((left, right) =>
    left.display_name.localeCompare(right.display_name, locale()),
  );
}
