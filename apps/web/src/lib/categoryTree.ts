import type { Category } from "$lib/api/types";

type CategoryTreeRow = {
  category: Category;
  depth: number;
  hasChildren: boolean;
};

function categoryChildren(
  values: readonly Category[],
): Map<string, Category[]> {
  const byParent = new Map<string, Category[]>();
  const knownIds = new Set(values.map((category) => category.id));
  for (const category of values) {
    const parentKey =
      category.parent_id && knownIds.has(category.parent_id)
        ? category.parent_id
        : "";
    byParent.set(parentKey, [...(byParent.get(parentKey) ?? []), category]);
  }
  for (const siblings of byParent.values()) {
    siblings.sort(
      (left, right) =>
        left.sort_order - right.sort_order ||
        left.display_name.localeCompare(right.display_name) ||
        left.id.localeCompare(right.id),
    );
  }
  return byParent;
}

export function categoryTreeOrder(values: readonly Category[]): Category[] {
  const byParent = categoryChildren(values);
  const ordered: Category[] = [];
  const visited = new Set<string>();
  const append = (parentId: string): void => {
    for (const category of byParent.get(parentId) ?? []) {
      if (visited.has(category.id)) continue;
      visited.add(category.id);
      ordered.push(category);
      append(category.id);
    }
  };
  append("");
  return ordered;
}

export function categoryTreeRows(
  values: readonly Category[],
  expanded: ReadonlySet<string>,
): CategoryTreeRow[] {
  const byParent = categoryChildren(values);
  const rows: CategoryTreeRow[] = [];
  const visited = new Set<string>();
  const append = (parentId: string, depth: number): void => {
    for (const category of byParent.get(parentId) ?? []) {
      if (visited.has(category.id)) continue;
      visited.add(category.id);
      const hasChildren = (byParent.get(category.id) ?? []).length > 0;
      rows.push({ category, depth, hasChildren });
      if (hasChildren && expanded.has(category.id)) {
        append(category.id, depth + 1);
      }
    }
  };
  append("", 0);
  // Keep malformed/orphaned roots visible instead of silently dropping them.
  const knownIds = new Set(values.map((category) => category.id));
  for (const category of values) {
    if (
      !visited.has(category.id) &&
      (!category.parent_id || !knownIds.has(category.parent_id))
    ) {
      const hasChildren = (byParent.get(category.id) ?? []).length > 0;
      rows.push({ category, depth: 0, hasChildren });
      visited.add(category.id);
    }
  }
  return rows;
}

export function reconcileCategoryExpansion(
  values: readonly Category[],
  expandedIds: readonly string[],
  initializeRoots: boolean,
  revealId: string | null = null,
): string[] {
  const byParent = categoryChildren(values);
  const knownIds = new Set(values.map((category) => category.id));
  const next = new Set([...expandedIds].filter((id) => knownIds.has(id)));
  if (initializeRoots) {
    for (const root of byParent.get("") ?? []) {
      if ((byParent.get(root.id) ?? []).length) next.add(root.id);
    }
  }
  if (revealId) {
    let current = values.find((category) => category.id === revealId);
    const seen = new Set<string>();
    while (current?.parent_id && !seen.has(current.parent_id)) {
      seen.add(current.parent_id);
      next.add(current.parent_id);
      current = values.find((category) => category.id === current?.parent_id);
    }
  }
  return [...next];
}

export function selectableCategoryParents(
  categories: readonly Category[],
  editingId: string | null,
): Category[] {
  const excluded = new Set<string>();
  if (editingId) {
    excluded.add(editingId);
    const descendants = [editingId];
    while (descendants.length) {
      const parentId = descendants.shift();
      if (!parentId) continue;
      for (const category of categories) {
        if (category.parent_id === parentId && !excluded.has(category.id)) {
          excluded.add(category.id);
          descendants.push(category.id);
        }
      }
    }
  }
  return categories.filter(
    (category) =>
      !category.archived_at &&
      category.governance_state === "governed" &&
      !excluded.has(category.id),
  );
}
