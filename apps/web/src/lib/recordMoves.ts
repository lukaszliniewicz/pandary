import { ApiError } from "$lib/api/client";
import { runCatalogueCommands } from "$lib/api/catalogueCommands";
import type { LocationNode } from "$lib/api/types";
import { recordTitle } from "$lib/recordTitle";
import { t } from "$lib/i18n";

/** A record the catalogue can move: what the row, menu and tree all share. */
export interface MovableRecord {
  id: string;
  title: string;
  parentId: string | null;
}

export interface RecordMoveResult {
  changed: boolean;
  summary: string;
  /** Where the record is now and its version after the move, if returned. */
  parentId: string | null;
  version: number | null;
}

function childrenByParent(
  nodes: readonly LocationNode[],
): Map<string, string[]> {
  const children = new Map<string, string[]>();
  for (const node of nodes) {
    if (!node.parent_id) continue;
    children.set(node.parent_id, [
      ...(children.get(node.parent_id) ?? []),
      node.id,
    ]);
  }
  return children;
}

/** The record and everything inside it, as far as the place tree shows. */
export function subtreeIds(
  nodes: readonly LocationNode[],
  rootId: string,
): Set<string> {
  const children = childrenByParent(nodes);
  const ids = new Set([rootId]);
  const pending = [rootId];
  while (pending.length) {
    for (const child of children.get(pending.pop()!) ?? []) {
      if (ids.has(child)) continue;
      ids.add(child);
      pending.push(child);
    }
  }
  return ids;
}

export function isContainerNode(node: LocationNode): boolean {
  // Same predicate as the server: promoted records count, whatever their kind.
  return (
    node.is_container ??
    Boolean(
      node.holds_items ||
      node.kind.is_structural ||
      node.kind.suggests_children,
    )
  );
}

export function placeName(node: LocationNode): string {
  return recordTitle(node.name, node.kind.display_name);
}

/** "Home › Study › Box 3"; the place itself last. */
export function placePath(
  nodes: readonly LocationNode[],
  id: string | null,
): string {
  if (!id) return t("Loose / unassigned");
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const names: string[] = [];
  const seen = new Set<string>();
  let current = byId.get(id);
  while (current && !seen.has(current.id) && names.length < 12) {
    seen.add(current.id);
    names.unshift(placeName(current));
    current = current.parent_id ? byId.get(current.parent_id) : undefined;
  }
  return names.length ? names.join(" › ") : t("Unlisted place");
}

/**
 * Whether a record may be dropped into a destination: a container, not the
 * record itself or anything inside it, and not where it already is.
 */
export function canMoveInto(
  nodes: readonly LocationNode[],
  record: MovableRecord,
  destinationId: string | null,
): boolean {
  return canMoveAllInto(nodes, [record], destinationId);
}

/**
 * The same test for several records: the destination must take every one of
 * them, and at least one must actually change place.
 */
export function canMoveAllInto(
  nodes: readonly LocationNode[],
  records: readonly MovableRecord[],
  destinationId: string | null,
): boolean {
  if (!records.some((record) => record.parentId !== destinationId))
    return false;
  if (destinationId === null) return true;
  const destination = nodes.find((node) => node.id === destinationId);
  if (!destination || !isContainerNode(destination)) return false;
  return !records.some((record) =>
    subtreeIds(nodes, record.id).has(destinationId),
  );
}

/** Ancestor IDs of a parent, nearest first, as far as the tree shows. */
function ancestorIds(
  nodes: readonly LocationNode[],
  parentId: string | null,
): string[] {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const ancestors: string[] = [];
  let current = parentId;
  while (current && !ancestors.includes(current)) {
    ancestors.push(current);
    current = byId.get(current)?.parent_id ?? null;
  }
  return ancestors;
}

/**
 * Drops any record that sits inside another one in the list: moving the
 * outer record already takes it along.
 */
export function topmostRecords(
  nodes: readonly LocationNode[],
  records: readonly MovableRecord[],
): MovableRecord[] {
  const ids = new Set(records.map((record) => record.id));
  return records.filter(
    (record) => !ancestorIds(nodes, record.parentId).some((id) => ids.has(id)),
  );
}

/** Innermost records first, so a box and its contents can go together. */
export function innermostFirst(
  nodes: readonly LocationNode[],
  records: readonly MovableRecord[],
): MovableRecord[] {
  return records
    .map((record, index) => ({
      record,
      index,
      depth: ancestorIds(nodes, record.parentId).length,
    }))
    .sort((left, right) => right.depth - left.depth || left.index - right.index)
    .map(({ record }) => record);
}

/** Batch failures read "Command 0 (move) failed: …"; people need the reason. */
export function moveErrorMessage(error: unknown): string {
  const message =
    error instanceof ApiError || error instanceof Error
      ? error.message
      : t("The record could not be moved.");
  return message.replace(/^Command \d+ \(move\) failed:\s*/, "");
}

/**
 * The reason a batch over several records failed, naming the record it
 * stopped at: "“Red toolbox” still holds things…".
 */
export function batchErrorMessage(
  error: unknown,
  records: readonly MovableRecord[],
  fallback: string,
): string {
  const message =
    error instanceof ApiError || error instanceof Error ? error.message : "";
  const match = /^Command (\d+) \((\w+)\) failed:\s*(.*)$/s.exec(message);
  if (!match) return message || fallback;
  const record = records[Number(match[1])];
  const reason = match[3] ?? "";
  if (record && /without live children/i.test(reason))
    return t(
      "“{title}” still holds things. Move or delete what is inside it first.",
      { title: record.title },
    );
  return record
    ? t("“{title}”: {reason}", { title: record.title, reason })
    : reason || fallback;
}

/** Where one record of a batch ended up, and its version afterwards. */
export interface RecordOutcome {
  record: MovableRecord;
  changed: boolean;
  parentId: string | null;
  version: number | null;
}

function outcomes(
  records: readonly MovableRecord[],
  receipt: Awaited<ReturnType<typeof runCatalogueCommands>>,
  fallbackParent: (record: MovableRecord) => string | null,
): RecordOutcome[] {
  return records.map((record, index) => {
    const node = receipt.nodes.find((entry) => entry.id === record.id);
    return {
      record,
      changed: receipt.results[index]?.changed ?? false,
      parentId: node ? node.parent_id : fallbackParent(record),
      version: node?.version ?? null,
    };
  });
}

/** Moves several records into one place in a single all-or-nothing batch. */
export async function moveRecords(
  records: readonly MovableRecord[],
  destinationId: string | null,
): Promise<RecordOutcome[]> {
  const receipt = await runCatalogueCommands(
    records.map((record) => ({
      op: "move" as const,
      node: record.id,
      to: destinationId,
      reason: "Moved in the web catalogue",
    })),
  );
  return outcomes(records, receipt, () => destinationId);
}

/**
 * Sends records back where they came from, each guarded by the version the
 * move left, so a later change to any of them refuses the whole Undo.
 */
export async function returnRecords(
  moves: readonly {
    record: MovableRecord;
    from: string | null;
    version: number;
  }[],
): Promise<RecordOutcome[]> {
  const records = moves.map((move) => move.record);
  const receipt = await runCatalogueCommands(
    moves.map((move) => ({
      op: "move" as const,
      node: move.record.id,
      to: move.from,
      expected_version: move.version,
      reason: "Undid a move in the web catalogue",
    })),
  );
  return outcomes(
    records,
    receipt,
    (record) => moves.find((move) => move.record.id === record.id)!.from,
  );
}

/**
 * Moves records to Trash in one batch, innermost first so a box can go with
 * its contents. Returns each record's version for Undo.
 */
export async function deleteRecords(
  nodes: readonly LocationNode[],
  records: readonly MovableRecord[],
): Promise<RecordOutcome[]> {
  const ordered = innermostFirst(nodes, records);
  const receipt = await runCatalogueCommands(
    ordered.map((record) => ({ op: "delete" as const, node: record.id })),
  );
  return outcomes(ordered, receipt, (record) => record.parentId);
}

/** Restores records from Trash, outermost first, guarded by version. */
export async function restoreRecords(
  deleted: readonly RecordOutcome[],
): Promise<void> {
  const ordered = [...deleted].reverse();
  await runCatalogueCommands(
    ordered.map((entry) => ({
      op: "restore_deleted" as const,
      node: entry.record.id,
      ...(entry.version ? { expected_version: entry.version } : {}),
    })),
  );
}

/**
 * Moves one record through the catalogue command batch, which refuses
 * archived, deleted and non-container destinations and containment cycles.
 * A fresh move carries no expected version: placing a record is idempotent,
 * and a search row's version can trail the record by a projection. Undo
 * passes the version the move left, so it never overrides a later move.
 */
export async function moveRecord(
  record: MovableRecord,
  destinationId: string | null,
  expectedVersion?: number,
): Promise<RecordMoveResult> {
  const receipt = await runCatalogueCommands([
    {
      op: "move",
      node: record.id,
      to: destinationId,
      reason: "Moved in the web catalogue",
      ...(expectedVersion ? { expected_version: expectedVersion } : {}),
    },
  ]);
  const result = receipt.results[0];
  const moved = receipt.nodes.find((node) => node.id === record.id);
  return {
    changed: result?.changed ?? false,
    summary: result?.summary ?? "",
    parentId: moved ? moved.parent_id : destinationId,
    version: moved?.version ?? null,
  };
}
