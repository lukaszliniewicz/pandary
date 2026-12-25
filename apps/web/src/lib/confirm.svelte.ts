import { t } from "$lib/i18n";

/**
 * One in-app confirmation at a time, answered in a shared dialog that AppShell
 * renders. `await confirmAction(...)` resolves true for the confirm button and
 * false for Cancel, Escape or the backdrop.
 */
export interface ConfirmRequest {
  title: string;
  body?: string;
  /** The confirm button's label, a verb: "Discard changes". */
  confirm: string;
  /** The cancel button's label. */
  cancel?: string;
  /** `danger` for actions that lose work or data. */
  tone?: "danger" | "neutral";
}

interface Pending extends ConfirmRequest {
  resolve: (confirmed: boolean) => void;
}

export const confirmation = $state<{ current: Pending | null }>({
  current: null,
});

export function confirmAction(request: ConfirmRequest): Promise<boolean> {
  // A newer question replaces an unanswered one; the old one counts as no.
  confirmation.current?.resolve(false);
  return new Promise((resolve) => {
    confirmation.current = { ...request, resolve };
  });
}

export function answerConfirmation(confirmed: boolean): void {
  const pending = confirmation.current;
  confirmation.current = null;
  pending?.resolve(confirmed);
}

/** The usual question before throwing away unsaved edits. */
export function confirmDiscard(
  consequence = t("If you leave now, your changes will be lost."),
): Promise<boolean> {
  return confirmAction({
    title: t("Discard unsaved changes?"),
    body: consequence,
    confirm: t("Discard changes"),
    cancel: t("Keep editing"),
    tone: "danger",
  });
}
