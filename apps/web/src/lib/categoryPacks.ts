import type {
  CategoryPack,
  CategoryPackChangeEntry,
  CategoryPackEntryAction,
  CategoryPackPreview,
  CategoryPackRemovalResult,
  CategoryPackUpdateResult,
} from "$lib/api/types";
import { t } from "$lib/i18n";

const actionLabels: Record<CategoryPackEntryAction, string> = {
  create: t("Create"),
  reuse: t("Reuse"),
  noop: t("Already present"),
  conflict: t("Conflict"),
  restore: t("Bring back"),
  leave_archived: t("Stays archived"),
};
const actionOrder: CategoryPackEntryAction[] = [
  "create",
  "restore",
  "reuse",
  "noop",
  "leave_archived",
  "conflict",
];

export function categoryPackGroups(preview: CategoryPackPreview | null) {
  if (!preview) return [];
  return actionOrder
    .map((action) => ({
      action,
      label: actionLabels[action],
      entries: preview.entries.filter((entry) => entry.action === action),
    }))
    .filter((group) => group.entries.length > 0);
}

export function categoryPackIsOutdated(pack: CategoryPack): boolean {
  return (
    pack.installation !== null &&
    (pack.installation.manifest_digest !== pack.manifest_digest ||
      pack.installation.manifest_revision !== pack.manifest_revision)
  );
}

export function categoryPackInstallationLabel(pack: CategoryPack): string {
  if (!pack.installation) return t("Available");
  return categoryPackIsOutdated(pack) ? t("Update available") : t("Installed");
}

export type CategoryPackChangeKind = "update" | "remove";

/** Why a category is left as it is; the rest needs no explanation. */
function reasonText({ reason, count }: CategoryPackChangeEntry): string {
  switch (reason) {
    case "in_use":
      return count === 1
        ? t("1 record uses it")
        : t("{count} records use it", { count });
    case "in_saved_view":
      return count === 1
        ? t("A saved view uses it")
        : t("{count} saved views use it", { count });
    case "in_proposed_correction":
      return t("A correction waiting for review uses it");
    case "active_subcategory":
      return t("It has a subcategory that stays");
    case "already_archived":
    case "archived_stable_key":
      return t("Archived already");
    case "inactive_or_missing_parent":
      return t("The category it belongs under is archived");
    case "normalized_sibling_collision":
      return t("You already have a category with this name there");
    case "legacy_stable_key":
    case "deterministic_id_collision":
    case "manifest_identity_changed":
      return t("Another category already uses its key");
    default:
      return "";
  }
}

export function categoryPackChangeGroups(
  result: CategoryPackUpdateResult | CategoryPackRemovalResult,
) {
  const groups =
    "added" in result
      ? [
          { title: t("Will be added"), entries: result.added },
          {
            title: t("Not added"),
            entries: result.left_alone.filter(
              (entry) => entry.reason !== "already_present",
            ),
          },
        ]
      : [
          { title: t("Will be archived"), entries: result.archived },
          { title: t("Stay as they are"), entries: result.kept },
        ];
  return groups
    .filter((group) => group.entries.length > 0)
    .map((group) => ({
      title: group.title,
      entries: group.entries.map((entry) => ({
        ...entry,
        why: reasonText(entry),
      })),
    }));
}

export interface CategoryPackImportIntent {
  readonly key: string;
  readonly body: Readonly<{
    manifest_revision: string;
    manifest_digest: string;
    operation_id: string;
  }>;
}

/** Retained only within the owning component/session, never persisted to storage. */
export function createCategoryPackImportIntent(
  preview: CategoryPackPreview,
  operationId: string,
): CategoryPackImportIntent {
  return Object.freeze({
    key: preview.key,
    body: Object.freeze({
      manifest_revision: preview.manifest_revision,
      manifest_digest: preview.manifest_digest,
      operation_id: operationId,
    }),
  });
}

export function categoryPackImportMatches(
  intent: CategoryPackImportIntent,
  preview: CategoryPackPreview,
): boolean {
  return (
    intent.key === preview.key &&
    intent.body.manifest_revision === preview.manifest_revision &&
    intent.body.manifest_digest === preview.manifest_digest
  );
}
