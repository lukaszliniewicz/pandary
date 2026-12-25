import type { LocationNode, LocationTree, NodeKind } from "$lib/api/types";
import { t } from "$lib/i18n";

export type ManagedNodeKind = NodeKind & {
  version: number;
  is_system: boolean;
  archived_at: string | null;
};

export type TypeDraft = {
  stableKey: string;
  displayName: string;
  icon: string;
  isStructural: boolean;
  suggestsChildren: boolean;
  usuallyPortable: boolean;
  labelByDefault: boolean;
};

export function emptyTypeDraft(): TypeDraft {
  return {
    stableKey: "",
    displayName: "",
    icon: "",
    isStructural: true,
    suggestsChildren: true,
    usuallyPortable: false,
    labelByDefault: false,
  };
}

export function typeDraftFor(value: ManagedNodeKind | null): TypeDraft {
  return value
    ? {
        stableKey: value.key,
        displayName: value.display_name,
        icon: value.icon ?? "",
        isStructural: value.is_structural,
        suggestsChildren: value.suggests_children,
        usuallyPortable: value.usually_portable,
        labelByDefault: value.label_by_default,
      }
    : emptyTypeDraft();
}

export function typePayload(draft: TypeDraft) {
  return {
    display_name: draft.displayName.trim(),
    icon: draft.icon.trim() || null,
    is_structural: draft.isStructural,
    suggests_children: draft.suggestsChildren,
    usually_portable: draft.usuallyPortable,
    label_by_default: draft.labelByDefault,
  };
}

export function flattenPlaces(
  tree: LocationTree,
): Array<LocationNode & { depth: number }> {
  const byId = new Map<string, LocationNode>();
  for (const node of tree.nodes)
    if (!byId.has(node.id)) byId.set(node.id, node);
  const children = new Map<string | null, LocationNode[]>();
  for (const node of tree.nodes) {
    const siblings = children.get(node.parent_id) ?? [];
    siblings.push(node);
    children.set(node.parent_id, siblings);
  }
  const visited = new Set<string>();
  const output: Array<LocationNode & { depth: number }> = [];
  // Iterative preorder preserves API order and handles long or cyclic hierarchies.
  const visit = (id: string) => {
    const pending = [{ id, depth: 0 }];
    while (pending.length) {
      const entry = pending.pop()!;
      const node = byId.get(entry.id);
      if (!node || visited.has(entry.id)) continue;
      visited.add(entry.id);
      output.push({ ...node, depth: entry.depth });
      const nested = children.get(entry.id) ?? [];
      for (let index = nested.length - 1; index >= 0; index--) {
        pending.push({ id: nested[index]!.id, depth: entry.depth + 1 });
      }
    }
  };
  for (const id of tree.roots) visit(id);
  for (const node of tree.nodes) if (!visited.has(node.id)) visit(node.id);
  return output;
}

/**
 * Places a record can be moved into: containers from the location tree,
 * excluding the record itself and everything inside it. The current parent
 * stays listed even when it is no longer a container, so the picker can
 * still show where the record is.
 */
export function moveDestinations(
  nodes: readonly LocationNode[],
  recordId: string,
  currentParentId: string | null,
): LocationNode[] {
  const children = new Map<string, string[]>();
  for (const node of nodes) {
    if (!node.parent_id) continue;
    const siblings = children.get(node.parent_id) ?? [];
    siblings.push(node.id);
    children.set(node.parent_id, siblings);
  }
  const excluded = new Set([recordId]);
  const pending = [recordId];
  while (pending.length) {
    for (const child of children.get(pending.pop()!) ?? []) {
      if (excluded.has(child)) continue;
      excluded.add(child);
      pending.push(child);
    }
  }
  const listed = new Set<string>();
  return nodes.filter((node) => {
    if (excluded.has(node.id) || listed.has(node.id)) return false;
    // Older servers omit is_container and list only container kinds.
    if (node.id !== currentParentId && node.is_container === false)
      return false;
    listed.add(node.id);
    return true;
  });
}

export function typeDetail(value: NodeKind): string {
  const parts: string[] = [];
  if (value.is_structural) parts.push(t("acts as a place"));
  if (value.suggests_children) parts.push(t("can contain things"));
  if (value.usually_portable) parts.push(t("usually portable"));
  if (value.label_by_default) parts.push(t("label by default"));
  return parts.length ? parts.join(" · ") : t("a flexible record type");
}
