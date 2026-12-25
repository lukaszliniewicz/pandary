import { ApiError } from "$lib/api/client";
import { runCatalogueCommands } from "$lib/api/catalogueCommands";
import type {
  AttributeDefinition,
  CatalogueCommand,
  CatalogueCommandReceipt,
} from "$lib/api/types";
import { attributeIsEditable } from "$lib/attributeDefinitions";
import { newUuid } from "$lib/browserCrypto";
import { withoutLoan } from "$lib/loans";
import { batchErrorMessage, type MovableRecord } from "$lib/recordMoves";
import { locale, t } from "$lib/i18n";

/** The most records one batch takes; the server refuses more. */
export const BULK_LIMIT = 200;

/** One kind of change, the same for every selected record. */
export type BulkChange =
  | { kind: "category"; action: "add" | "remove"; categoryId: string }
  | { kind: "category"; action: "replace"; categoryId: string | null }
  | { kind: "tag"; action: "add" | "remove"; tag: string }
  | { kind: "collection"; action: "add" | "remove"; collectionId: string }
  | {
      kind: "property";
      action: "set";
      key: string;
      /** The property as the form showed it; another one may have other units. */
      revision: number;
      value: unknown;
      unit: string | null;
      /** Also overwrite confirmed values instead of filling only the gaps. */
      replaceConfirmed: boolean;
    }
  | { kind: "property"; action: "clear"; key: string };

export function bulkCommand(
  change: BulkChange,
  node: string,
  expectedVersion?: number,
): CatalogueCommand {
  const base = {
    node,
    ...(expectedVersion ? { expected_version: expectedVersion } : {}),
  };
  switch (change.kind) {
    case "category":
      return change.action === "replace"
        ? {
            ...base,
            op: "set_categories",
            categories: change.categoryId ? [change.categoryId] : [],
          }
        : {
            ...base,
            op: change.action === "add" ? "add_category" : "remove_category",
            category: change.categoryId,
          };
    case "tag":
      return {
        ...base,
        op: change.action === "add" ? "add_tags" : "remove_tags",
        tags: [change.tag],
      };
    case "collection":
      return {
        ...base,
        op:
          change.action === "add"
            ? "add_to_collection"
            : "remove_from_collection",
        collection: change.collectionId,
      };
    case "property":
      return change.action === "clear"
        ? { ...base, op: "clear_property", key: change.key }
        : {
            ...base,
            op: "set_property",
            key: change.key,
            value: change.value,
            unit: change.unit,
            expected_definition_revision: change.revision,
            only_if_empty: !change.replaceConfirmed,
          };
  }
}

/** What a change would do, as the server worked it out without saving. */
export interface BulkPreview {
  change: BulkChange;
  /** Records that would change, with the version they had when checked. */
  changing: { record: MovableRecord; version: number | null }[];
  /** Nothing to do: they already are as asked. */
  unchanged: MovableRecord[];
  /** Another confirmed value stays, because only gaps are filled. */
  kept: MovableRecord[];
  /** A confirmed value would be removed or overwritten. */
  losing: MovableRecord[];
  /** A suggestion nobody has checked would be confirmed, removed or replaced. */
  suggestions: MovableRecord[];
}

export async function previewBulkEdit(
  change: BulkChange,
  records: readonly MovableRecord[],
): Promise<BulkPreview> {
  const receipt = await runCatalogueCommands(
    records.map((record) => bulkCommand(change, record.id)),
    { dryRun: true },
  );
  const versions = new Map(
    receipt.nodes.map((node) => [node.id, node.previous_version ?? null]),
  );
  const preview: BulkPreview = {
    change,
    changing: [],
    unchanged: [],
    kept: [],
    losing: [],
    suggestions: [],
  };
  records.forEach((record, index) => {
    const result = receipt.results[index];
    if (!result?.changed) {
      (result?.kept_confirmed ? preview.kept : preview.unchanged).push(record);
      return;
    }
    preview.changing.push({ record, version: versions.get(record.id) ?? null });
    if (result.replaced_confirmed) preview.losing.push(record);
    if (result.replaced_suggestion) preview.suggestions.push(record);
  });
  return preview;
}

/** What Undo needs: the change to make in return, and each record's version. */
export interface BulkUndo {
  change: BulkChange;
  entries: { record: MovableRecord; version: number }[];
  /** Repeating Undo after a lost answer must not do it twice. */
  operationId: string;
}

/**
 * The opposite of an applied change, where there is an exact one. Categories and
 * properties have none, and neither has a tag that was only suggested somewhere:
 * putting a suggestion back would make it look confirmed.
 */
function undoFor(
  change: BulkChange,
  records: readonly MovableRecord[],
  receipt: CatalogueCommandReceipt,
): BulkUndo | null {
  if (change.kind !== "tag" && change.kind !== "collection") return null;
  if (receipt.results.some((result) => result.replaced_suggestion)) return null;
  const versions = new Map(
    receipt.nodes.map((node) => [node.id, node.version]),
  );
  const entries = records.flatMap((record, index) => {
    const version = versions.get(record.id);
    return receipt.results[index]?.changed && version
      ? [{ record, version }]
      : [];
  });
  if (!entries.length) return null;
  return {
    change: {
      ...change,
      action: change.action === "add" ? "remove" : "add",
    },
    entries,
    operationId: newUuid(),
  };
}

export interface BulkOutcome {
  changed: number;
  undo: BulkUndo | null;
}

/**
 * Makes the change a preview described, on the records it said would change and
 * only if none of them has changed since. Repeat a failed attempt with the same
 * operation ID, so a batch that did arrive is not applied twice.
 */
export async function applyBulkEdit(
  preview: BulkPreview,
  operationId: string = newUuid(),
): Promise<BulkOutcome> {
  const receipt = await runCatalogueCommands(
    preview.changing.map(({ record, version }) =>
      bulkCommand(preview.change, record.id, version ?? undefined),
    ),
    { operationId },
  );
  return {
    changed: receipt.results.filter((result) => result.changed).length,
    undo: undoFor(
      preview.change,
      preview.changing.map(({ record }) => record),
      receipt,
    ),
  };
}

export async function undoBulkEdit(undo: BulkUndo): Promise<void> {
  await runCatalogueCommands(
    undo.entries.map(({ record, version }) =>
      bulkCommand(undo.change, record.id, version),
    ),
    { operationId: undo.operationId },
  );
}

/** Whether a batch got no answer that says if it was saved. */
export function maybeSaved(error: unknown): boolean {
  return !(error instanceof ApiError) || error.status >= 500;
}

/** Whether a property was revised after the form was filled in. */
export function propertyChangedSince(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.status === 409 &&
    /differs from the expected/i.test(error.message)
  );
}

/** Whether a batch was refused because a record changed after it was checked. */
export function changedSince(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.status === 409 &&
    /version conflict/i.test(error.message)
  );
}

export function bulkErrorMessage(
  error: unknown,
  records: readonly MovableRecord[],
): string {
  return batchErrorMessage(
    error,
    records,
    t("The records could not be changed."),
  );
}

/**
 * The properties all of these kinds can have and this form can edit: the newest
 * active definition of each, most prominent first.
 */
export function bulkProperties(
  definitions: readonly AttributeDefinition[],
  kinds: readonly string[],
): AttributeDefinition[] {
  const newest = new Map<string, AttributeDefinition>();
  for (const definition of definitions) {
    const prior = newest.get(definition.key);
    if (
      definition.retired_at === null &&
      (!prior || definition.revision > prior.revision)
    )
      newest.set(definition.key, definition);
  }
  return withoutLoan([...newest.values()], kinds)
    .filter(
      (definition) =>
        attributeIsEditable(definition) &&
        kinds.every((kind) => definition.applicable_kind_keys.includes(kind)),
    )
    .sort(
      (a, b) =>
        b.display_priority - a.display_priority ||
        a.display_name.localeCompare(b.display_name, locale()),
    );
}
