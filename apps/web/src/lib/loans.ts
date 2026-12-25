import { runCatalogueCommands } from "$lib/api/catalogueCommands";
import { ApiError } from "$lib/api/client";
import type { CatalogueCommand } from "$lib/api/types";
import { failureReason } from "$lib/components/LoadError.svelte";
import { notify } from "$lib/stores/toasts";
import { t } from "$lib/i18n";

/** Who has a record. No borrower means it only has a date to be back by. */
export interface Loan {
  lentTo: string | null;
  lentOn: string | null;
  dueBack: string | null;
}

/** A loan with the record it is about. */
export interface LentRecord extends Loan {
  id: string;
  title: string;
  /** The version the loan was read at, so a newer loan is never overwritten. */
  version: number;
}

interface RecordedValue {
  key: string;
  value: unknown;
  review_state?: string;
}

interface Definition {
  key: string;
  value_type: string;
  applicable_kind_keys: readonly string[];
  retired_at?: string | null;
}

const LOAN_KEYS = ["lent_to", "lent_on", "due_back"];

/** Whether a key is part of a loan, which is shown and changed as a whole. */
export const isLoanKey = (key: string): boolean => LOAN_KEYS.includes(key);

/** False when "Lent to" is retired or not meant for one of these kinds. */
export const canLend = (
  definitions: readonly Definition[],
  kindKeys: readonly string[],
): boolean =>
  definitions.some(
    (item) =>
      item.key === "lent_to" &&
      item.value_type === "text" &&
      !item.retired_at &&
      kindKeys.every((kind) => item.applicable_kind_keys.includes(kind)),
  );

/**
 * What the property forms offer. Who has a record and since when are changed with Lend
 * and Returned, so nobody ends up with another person's return date. A return date on
 * its own, for something you borrowed, stays an ordinary property.
 */
export function withoutLoan<Item extends Definition>(
  definitions: readonly Item[],
  kindKeys: readonly string[],
  lent = false,
): Item[] {
  if (!canLend(definitions, kindKeys)) return [...definitions];
  return definitions.filter(
    ({ key, value_type }) =>
      key !== "lent_to" &&
      // A workspace may use one of the keys for something else than a date.
      !(value_type === "date" && key === "lent_on") &&
      !(value_type === "date" && key === "due_back" && lent),
  );
}

const CALENDAR_DATE = /^\d{4}-\d{2}-\d{2}$/;

/** The loan on a record, or null when it is at home. */
export function loanOf(attributes: readonly RecordedValue[]): Loan | null {
  const confirmed = (key: string): string | null => {
    const value = attributes.find(
      (item) =>
        item.key === key &&
        (item.review_state === "accepted" || item.review_state === "edited"),
    )?.value;
    return typeof value === "string" && value.trim() ? value.trim() : null;
  };
  // A workspace may use one of the keys for something else than a date.
  const day = (key: string): string | null => {
    const value = confirmed(key);
    return value && CALENDAR_DATE.test(value) ? value : null;
  };
  const loan = {
    lentTo: confirmed("lent_to"),
    lentOn: day("lent_on"),
    dueBack: day("due_back"),
  };
  return loan.lentTo || loan.dueBack ? loan : null;
}

/** People with what they have, whatever the capitals their name was typed in. */
export function byBorrower<Item extends { lent_to: string }>(
  items: readonly Item[],
): { name: string; items: Item[] }[] {
  const people: Record<string, { name: string; items: Item[] }> = {};
  for (const item of items) {
    const name = item.lent_to.trim();
    (people[name.toLowerCase()] ??= { name, items: [] }).items.push(item);
  }
  return Object.values(people);
}

/** Puts a loan back the way it was. */
function restore(loan: LentRecord, version: number): CatalogueCommand {
  const target = { node: loan.id, expected_version: version };
  return loan.lentTo
    ? {
        ...target,
        op: "lend",
        lent_to: loan.lentTo,
        lent_on: loan.lentOn,
        due_back: loan.dueBack,
      }
    : { ...target, op: "set_property", key: "due_back", value: loan.dueBack };
}

export const changedMeanwhile = (error: unknown): string =>
  error instanceof ApiError && error.status === 409
    ? t(
        "Something changed there in the meantime, so nothing was saved. Look again and repeat it.",
      )
    : failureReason(error);

/**
 * Ends the loans and offers to take that back, because one press forgets who
 * had the thing. `onchange` reloads what is on screen after either.
 */
export async function returnLoans(
  loans: readonly LentRecord[],
  onchange: () => void,
): Promise<void> {
  try {
    const { nodes } = await runCatalogueCommands(
      loans.map((loan) => ({
        op: "return",
        node: loan.id,
        expected_version: loan.version,
      })),
    );
    const versions = new Map(nodes.map((node) => [node.id, node.version]));
    const undo = async () => {
      try {
        await runCatalogueCommands(
          loans.map((loan) =>
            restore(loan, versions.get(loan.id) ?? loan.version),
          ),
        );
        notify(t("Put back as lent out."), "positive");
      } catch (error) {
        notify(changedMeanwhile(error), "danger");
      }
      onchange();
    };
    notify(
      t(
        "{count, plural, one {“{title}” is back.} other {# things are back.}}",
        {
          count: loans.length,
          title: loans[0]?.title ?? "",
        },
      ),
      "positive",
      10_000,
      { label: t("Undo"), run: () => void undo() },
    );
  } catch (error) {
    notify(changedMeanwhile(error), "danger");
  }
  onchange();
}
