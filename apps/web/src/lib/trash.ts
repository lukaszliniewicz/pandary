import { recordTitle } from "$lib/recordTitle";

export interface DeletedItem {
  node_id: string;
  display_name: string | null;
  version: number;
  deleted_at: string;
  purge_after: string;
}

export interface DeletedPage {
  items: DeletedItem[];
  total: number;
  next_cursor: string | null;
  has_more: boolean;
}

export interface RestorePacket {
  readonly nodeId: string;
  readonly expectedVersion: number;
  readonly operationId: string;
  readonly displayName: string;
}

interface RestoreReceipt {
  tombstone_id: string;
  node_id: string;
  state: "restored";
  deleted_at: string;
  deletion_version: number;
  purge_after: string;
  restored_at: string;
  restoration_version: number;
}

export function canRestore(item: DeletedItem, now: number): boolean {
  const deadline = Date.parse(item.purge_after);
  return Number.isFinite(deadline) && deadline > now;
}

export function restorePacketFor(
  item: DeletedItem,
  operationId: string,
): RestorePacket {
  return Object.freeze({
    nodeId: item.node_id,
    expectedVersion: item.version,
    operationId,
    displayName: recordTitle(item.display_name, "Item"),
  });
}

export function isRestoredReceipt(
  value: unknown,
  packet: RestorePacket,
): value is RestoreReceipt {
  if (!value || typeof value !== "object") return false;
  const receipt = value as Partial<RestoreReceipt>;
  return (
    receipt.node_id === packet.nodeId &&
    receipt.state === "restored" &&
    typeof receipt.tombstone_id === "string" &&
    receipt.tombstone_id.length > 0 &&
    typeof receipt.deletion_version === "number" &&
    Number.isInteger(receipt.deletion_version) &&
    receipt.deletion_version > 0 &&
    receipt.deletion_version <= packet.expectedVersion &&
    receipt.restoration_version === packet.expectedVersion + 1 &&
    typeof receipt.deleted_at === "string" &&
    Number.isFinite(Date.parse(receipt.deleted_at)) &&
    typeof receipt.purge_after === "string" &&
    Number.isFinite(Date.parse(receipt.purge_after)) &&
    typeof receipt.restored_at === "string" &&
    Number.isFinite(Date.parse(receipt.restored_at))
  );
}
