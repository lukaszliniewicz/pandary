import { runCatalogueCommands } from "$lib/api/catalogueCommands";
import { newUuid } from "$lib/browserCrypto";
import { changedMeanwhile } from "$lib/loans";
import { notify } from "$lib/stores/toasts";
import { t } from "$lib/i18n";

export const MAX_QUANTITY = 1_000_000;

/** How many of a thing there are, and how many there should be. */
export interface Stock {
  /** Null when nobody counted; then it is one thing. */
  quantity: number | null;
  minimum: number | null;
  /** What a person put on the list, whatever the minimum says. */
  toBuy: number | null;
}

/** A count to change, with what is needed to take that back. */
export interface StockedRecord {
  id: string;
  title: string;
  version: number;
  toBuy: number | null;
}

interface Definition {
  key: string;
  value_type: string;
  applicable_kind_keys: readonly string[];
  retired_at?: string | null;
}

/** False when "Keep at least" is retired or not meant for this kind. */
export const canStock = (
  definitions: readonly Definition[],
  kindKey: string,
): boolean =>
  definitions.some(
    (item) =>
      item.key === "minimum_quantity" &&
      item.value_type === "number" &&
      !item.retired_at &&
      item.applicable_kind_keys.includes(kindKey),
  );

/** The stock among current values. A workspace may use a key for something else than a number. */
export function readStock(values: Readonly<Record<string, unknown>>): Stock {
  const number = (key: string): number | null => {
    const value = values[key];
    return typeof value === "number" ? value : null;
  };
  return {
    quantity: number("quantity"),
    minimum: number("minimum_quantity"),
    toBuy: number("to_buy"),
  };
}

/** The stock of a record, from what a person confirmed in properties still in use. */
export const stockOf = (
  attributes: readonly {
    key: string;
    value: unknown;
    review_state?: string;
  }[],
  definitions: readonly Definition[],
): Stock => {
  const inUse = new Set(
    definitions
      .filter((item) => item.value_type === "number" && !item.retired_at)
      .map(({ key }) => key),
  );
  return readStock(
    Object.fromEntries(
      attributes
        .filter(
          ({ key, review_state }) =>
            inUse.has(key) &&
            ["accepted", "edited"].includes(review_state ?? ""),
        )
        .map(({ key, value }) => [key, value]),
    ),
  );
};

export const isStocked = ({ minimum, toBuy }: Stock): boolean =>
  minimum !== null || toBuy !== null;

/** Whether a value is part of the stock, which is shown as one line. */
export const isStockValue = (key: string, value: unknown): boolean =>
  (key === "minimum_quantity" || key === "to_buy") && typeof value === "number";

/** How many to buy now: up to the minimum, or what was asked for if that is more. */
export const buyCount = ({ quantity, minimum, toBuy }: Stock): number =>
  isStocked({ quantity, minimum, toBuy })
    ? Math.max((minimum ?? 0) - (quantity ?? 1), toBuy ?? 0, 0)
    : 0;

/** "2 left, keep at least 4" */
export function stockText({
  quantity,
  minimum,
}: Pick<Stock, "quantity" | "minimum">): string {
  if (minimum === null)
    return quantity === 0
      ? t("None left")
      : t("{quantity, number} left", { quantity: quantity ?? 1 });
  return quantity === 0
    ? t("None left, keep at least {minimum, number}", { minimum })
    : t("{quantity, number} left, keep at least {minimum, number}", {
        quantity: quantity ?? 1,
        minimum,
      });
}

// A change that may have arrived although its answer got lost is sent again under the
// same ID, so it counts once. A new version means it did arrive, or somebody else's did.
let unanswered = { change: "", operationId: "" };

/**
 * Counts what was used or bought and offers to take that back. It sends how many, not
 * how many are left, so changes made at the same time add up. `onchange` reloads what is
 * on screen after either, and is waited for. False when nothing was saved.
 */
export async function changeCount(
  record: StockedRecord,
  by: number,
  onchange: () => void | Promise<void>,
): Promise<boolean> {
  const change = `${record.id} ${record.version} ${by}`;
  if (unanswered.change !== change)
    unanswered = { change, operationId: newUuid() };
  let saved = false;
  try {
    const { nodes, results } = await runCatalogueCommands(
      [{ op: "change_quantity", node: record.id, by }],
      { operationId: unanswered.operationId },
    );
    unanswered = { change: "", operationId: "" };
    saved = true;
    if (!results[0]?.changed)
      notify(t("There is none left to use."), "neutral");
    else {
      const { version, previous_version: before } = nodes[0] ?? {};
      const undo = async () => {
        try {
          await runCatalogueCommands([
            {
              op: "change_quantity",
              node: record.id,
              by: -by,
              expected_version: version,
            },
            // Adding also counts towards what is still to buy.
            ...(record.toBuy === null
              ? []
              : [
                  {
                    op: "set_property" as const,
                    node: record.id,
                    key: "to_buy",
                    value: record.toBuy,
                  },
                ]),
          ]);
          notify(t("Counted back."), "positive");
        } catch (error) {
          notify(changedMeanwhile(error), "danger");
        }
        await onchange();
      };
      notify(
        by < 0
          ? by === -1
            ? t("Used one of “{title}”.", { title: record.title })
            : t("Used {count, number} of “{title}”.", {
                count: -by,
                title: record.title,
              })
          : t("Added {by, number} to “{title}”.", {
              by,
              title: record.title,
            }),
        "positive",
        10_000,
        // Somebody else changed it since, so what to go back to is not known here.
        before === record.version
          ? { label: t("Undo"), run: () => void undo() }
          : undefined,
      );
    }
  } catch (error) {
    notify(changedMeanwhile(error), "danger");
  }
  await onchange();
  return saved;
}
