import type { LocationNode } from "$lib/api/types";

/** Keep visible tree order while tolerating orphan, duplicate and cyclic input. */
export function flattenCaptureLocations(
  locations: LocationNode[],
): Array<LocationNode & { depth: number }> {
  const ids = new Set(locations.map((location) => location.id));
  const children = new Map<string, LocationNode[]>();
  for (const location of locations) {
    if (location.parent_id) {
      const siblings = children.get(location.parent_id) ?? [];
      siblings.push(location);
      children.set(location.parent_id, siblings);
    }
  }
  const output: Array<LocationNode & { depth: number }> = [];
  const visited = new Set<string>();
  const walk = (root: LocationNode) => {
    const stack = [{ location: root, depth: 0 }];
    while (stack.length) {
      const next = stack.pop()!;
      if (visited.has(next.location.id)) continue;
      visited.add(next.location.id);
      output.push({ ...next.location, depth: next.depth });
      const descendants = children.get(next.location.id) ?? [];
      for (let index = descendants.length - 1; index >= 0; index--)
        stack.push({ location: descendants[index]!, depth: next.depth + 1 });
    }
  };
  for (const location of locations)
    if (!location.parent_id || !ids.has(location.parent_id)) walk(location);
  // Disconnected malformed cycles remain selectable, once each, without recursion.
  for (const location of locations)
    if (!visited.has(location.id)) walk(location);
  return output;
}
