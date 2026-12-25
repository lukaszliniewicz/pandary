import { t } from "$lib/i18n";
import { kindName as builtInKindName } from "$lib/i18n/builtInNames";

/**
 * The name a record shows everywhere: the title the server resolved for it
 * (its own name, an accepted title or a suggestion still under review), and
 * otherwise "Unnamed (Box)". One rule, so a record never reads differently on
 * Find, its own page, its container's contents or a dialog.
 */
export function recordTitle(
  title: string | null | undefined,
  kindName: string | null | undefined,
): string {
  const shown = title?.trim();
  if (shown) return shown;
  return t("Unnamed ({kind})", {
    kind: builtInKindName(kindName?.trim() || "Item"),
  });
}
