import type {
  CatalogueCommand,
  CatalogueResult,
  EarlierPart,
  FittedPart,
  LeftAs,
} from "$lib/api/types";
import { formatBreadcrumb } from "$lib/recordCodes";
import { recordTitle } from "$lib/recordTitle";
import { locale, t } from "$lib/i18n";

export const LEFT_AS: Record<LeftAs, string> = {
  worn_out: t("Worn out"),
  thrown_away: t("Thrown away"),
  sold: t("Sold"),
  given_away: t("Given away"),
  lost: t("Lost"),
  taken_apart: t("Taken apart"),
};

const FATE_AS: Record<LeftAs, string> = {
  worn_out: t("worn out"),
  thrown_away: t("thrown away"),
  sold: t("sold"),
  given_away: t("given away"),
  lost: t("lost"),
  taken_apart: t("taken apart"),
};

/** What a person can say of one thing. Taking it apart has its own dialog. */
export const FATES: readonly LeftAs[] = [
  "worn_out",
  "thrown_away",
  "sold",
  "given_away",
  "lost",
];

/** A record somebody can choose as a part, or as the thing to fit one in. */
export interface PickedRecord {
  id: string;
  title: string;
  kindKey: string;
  code: string | null;
  photoId: string | null;
  place: string;
  parentId: string | null;
  isPart: boolean;
  /** More than 1 is a lot, from which only one is taken. */
  quantity: number;
}

/** What a part is fitted in and where that is: "Part of Sensor, in Living room". */
export function partOf(
  result: Pick<CatalogueResult, "breadcrumb" | "is_part">,
): string | null {
  const around = result.breadcrumb.slice(0, -1);
  const whole = around.pop();
  if (!result.is_part || !whole) return null;
  return around.length
    ? t("Part of {whole}, in {around}", {
        whole: formatBreadcrumb([whole]),
        around: formatBreadcrumb(around),
      })
    : t("Part of {whole}", { whole: formatBreadcrumb([whole]) });
}

export function pickedRecord(result: CatalogueResult): PickedRecord {
  return {
    id: result.id,
    title: recordTitle(result.title, result.kind.display_name),
    kindKey: result.kind.key,
    code: result.code ?? null,
    photoId: result.representative_media_id,
    place: partOf(result) ?? formatBreadcrumb(result.breadcrumb.slice(0, -1)),
    parentId: result.parent_id,
    isPart: result.is_part ?? false,
    // A count that a model only suggested does not make it a lot.
    quantity: Math.max(result.quantity ?? 1, 1),
  };
}

/** One of a lot is taken from it; anything else goes as it is. */
export const fitCommand = (
  part: { id: string; quantity: number; version?: number },
  whole: string,
): CatalogueCommand => ({
  ...(part.quantity > 1 ? { op: "take", count: 1 } : { op: "move" }),
  node: part.id,
  to: whole,
  as_part: true,
  ...(part.version ? { expected_version: part.version } : {}),
});

/** A new thing made of the chosen ones, all in one step. */
export function buildCommands(
  name: string,
  placeId: string | null,
  parts: readonly { id: string; quantity: number }[],
): CatalogueCommand[] {
  return [
    { op: "create", ref: "whole", name, kind: "item", parent: placeId },
    ...parts.map((part) => fitCommand(part, "ref:whole")),
  ];
}

/** Every part goes back where it was, and the empty thing may go too. */
export function takeApartCommands(
  whole: { id: string; version: number },
  parts: readonly FittedPart[],
  archive: boolean,
): CatalogueCommand[] {
  return [
    ...parts.map((part): CatalogueCommand => ({
      op: "move",
      node: part.id,
      to: part.kept_before?.id ?? null,
      expected_version: part.version,
      reason: "Taken apart",
    })),
    ...(archive
      ? [
          {
            op: "archive",
            node: whole.id,
            reason: "taken_apart",
            expected_version: whole.version,
          } satisfies CatalogueCommand,
        ]
      : []),
  ];
}

const DAY: Intl.DateTimeFormatOptions = {
  day: "numeric",
  month: "short",
  year: "numeric",
};

/** "3 Feb 2026 to 24 Dec 2026" */
export function partPeriod(part: {
  fitted_at: string | null;
  left_at?: string | null;
}): string {
  const day = (value: string): string =>
    new Date(value).toLocaleDateString(locale(), DAY);
  if (!part.fitted_at)
    return part.left_at
      ? t("Until {leftAt}", { leftAt: day(part.left_at) })
      : "";
  if (!part.left_at)
    return t("Since {fittedAt}", { fittedAt: day(part.fitted_at) });
  const [from, to] = [day(part.fitted_at), day(part.left_at)];
  return from === to ? from : t("{from} to {to}", { from, to });
}

/** Where an earlier part is, or what became of it. */
export function partFate(part: EarlierPart): string {
  if (part.left_as) return FATE_AS[part.left_as];
  if (part.archived) return t("archived");
  return part.now_in
    ? t("now in {title}", { title: part.now_in.title ?? t("another record") })
    : t("now loose");
}
