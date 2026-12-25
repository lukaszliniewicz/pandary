<script lang="ts" module>
  // Open dialogs, innermost last. Only the innermost one answers keys and keeps
  // focus, and the page scroll stays locked until the last one closes.
  const openDialogs: HTMLElement[] = [];
  let lockedOverflow: string | null = null;

  // A button that is disabled as it opens a dialog has lost its focus by then in some
  // browsers. It is still where the person was.
  let lastFocus: EventTarget | null = null;
  if (typeof document !== "undefined")
    document.addEventListener("focusin", ({ target }) => (lastFocus = target));

  function focusBeforeOpening(): HTMLElement | null {
    const active = document.activeElement as HTMLElement | null;
    if (active && active !== document.body) return active;
    return lastFocus instanceof HTMLElement && lastFocus.matches(":disabled")
      ? lastFocus
      : active;
  }

  const FOCUSABLE = [
    "a[href]",
    "area[href]",
    "button:not([disabled])",
    "input:not([disabled]):not([type='hidden'])",
    "select:not([disabled])",
    "textarea:not([disabled])",
    "audio[controls]",
    "video[controls]",
    "[contenteditable]:not([contenteditable='false'])",
    "[tabindex]:not([tabindex='-1'])",
  ].join(",");

  function visible(element: HTMLElement): boolean {
    if (element.closest("[inert], [hidden]")) return false;
    // jsdom has no layout; treat everything as visible there.
    return typeof element.checkVisibility === "function"
      ? element.checkVisibility()
      : true;
  }

  export function focusableIn(root: HTMLElement): HTMLElement[] {
    return [...root.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(visible);
  }
</script>

<script lang="ts">
  import { onMount, tick, type Snippet } from "svelte";

  type CloseReason = "escape" | "backdrop";

  interface Props {
    /** Id of the heading that names the dialog. Give this or `label`. */
    labelledby?: string;
    /** Accessible name when there is no visible heading. */
    label?: string;
    describedby?: string;
    role?: "dialog" | "alertdialog";
    /**
     * The user asked to close: Escape, or a click that started and ended on the
     * backdrop. The caller decides; a dialog with unsaved edits can ask first.
     */
    onclose: (reason: CloseReason) => void;
    /** While busy, Escape and the backdrop do nothing. */
    busy?: boolean;
    closeOnBackdrop?: boolean;
    /**
     * Element or selector inside the dialog to focus on opening. Without it, an
     * element marked `data-autofocus`, then the first field, then the dialog.
     */
    initialFocus?: HTMLElement | string | null;
    /** Where focus goes on closing; defaults to what had it on opening. */
    returnFocus?: HTMLElement | null;
    /** `dark` for full-screen viewers such as the photo lightbox. */
    backdrop?: "dim" | "dark";
    /**
     * Keys pressed inside the dialog, before its own Escape and Tab handling.
     * Call `preventDefault()` to keep the dialog from acting on a key.
     */
    onkeydown?: (event: KeyboardEvent) => void;
    /** `top` for short confirmations, which read better near the eye line. */
    align?: "center" | "top";
    children: Snippet;
  }

  const {
    labelledby,
    label,
    describedby,
    role = "dialog",
    onclose,
    busy = false,
    closeOnBackdrop = true,
    initialFocus = null,
    returnFocus = null,
    backdrop = "dim",
    align = "center",
    onkeydown,
    children,
  }: Props = $props();

  let dialog = $state<HTMLDivElement>();
  let pressStartedOnBackdrop = false;
  let lastFocused: HTMLElement | null = null;

  function innermost(): boolean {
    return dialog !== undefined && openDialogs.at(-1) === dialog;
  }

  function focusStart(): void {
    if (!dialog) return;
    const requested =
      typeof initialFocus === "string"
        ? dialog.querySelector<HTMLElement>(initialFocus)
        : initialFocus;
    // A field if there is one; otherwise the dialog itself, so its name is read
    // and Tab moves on to the first control.
    const target =
      requested ??
      dialog.querySelector<HTMLElement>("[data-autofocus]") ??
      focusableIn(dialog).find((element) =>
        element.matches("input, select, textarea"),
      ) ??
      dialog;
    target.focus();
  }

  onMount(() => {
    if (!labelledby && !label && import.meta.env.DEV)
      console.warn("Dialog needs labelledby or label for its accessible name");
    const restore = returnFocus ?? focusBeforeOpening();
    const element = dialog;
    if (!element) return;
    openDialogs.push(element);
    if (openDialogs.length === 1) {
      lockedOverflow = document.body.style.overflow;
      document.body.style.overflow = "hidden";
    }
    focusStart();
    return () => {
      const index = openDialogs.indexOf(element);
      if (index >= 0) openDialogs.splice(index, 1);
      if (openDialogs.length === 0 && lockedOverflow !== null) {
        document.body.style.overflow = lockedOverflow;
        lockedOverflow = null;
      }
      if (!restore) return;
      if (restore.isConnected) restore.focus();
      // The trigger may still be disabled in the flush that closes the dialog
      // (it was busy too); try once more when that flush is done.
      void tick().then(() => {
        const active = document.activeElement;
        if (restore.isConnected && (!active || active === document.body))
          restore.focus();
      });
    };
  });

  // A control that disables itself while busy (Save, say) would drop focus onto
  // the page, where page shortcuts listen. Keep it in the dialog.
  $effect(() => {
    if (!busy || !dialog || !innermost()) return;
    const active = document.activeElement;
    if (
      active === document.body ||
      (active instanceof HTMLElement &&
        dialog.contains(active) &&
        active.matches(":disabled"))
    )
      dialog.focus();
  });

  /** Moves focus to the dialog itself, for callers that remove the focused control. */
  export function focus(): void {
    dialog?.focus();
  }

  function requestClose(reason: CloseReason): void {
    if (!busy) onclose(reason);
  }

  function trapTab(event: KeyboardEvent): void {
    if (!dialog) return;
    const controls = focusableIn(dialog);
    const first = controls[0];
    const last = controls.at(-1);
    if (!first || !last) {
      event.preventDefault();
      dialog.focus();
      return;
    }
    const active = document.activeElement;
    const inside = active instanceof Node && dialog.contains(active);
    if (event.shiftKey && (active === first || active === dialog || !inside)) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && (active === last || !inside)) {
      event.preventDefault();
      first.focus();
    }
  }

  function handleKey(event: KeyboardEvent): void {
    // Escape while composing text cancels the composition, not the dialog.
    if (event.defaultPrevented || event.isComposing) return;
    if (event.key === "Escape") {
      event.preventDefault();
      requestClose("escape");
    } else if (event.key === "Tab") {
      trapTab(event);
    }
  }

  function dialogKeydown(event: KeyboardEvent): void {
    // Keys typed in a dialog belong to it: page shortcuts on the window must not
    // see them. A nested dialog sits inside this one and stops them first.
    event.stopPropagation();
    if (!innermost()) return;
    onkeydown?.(event);
    handleKey(event);
  }

  function windowKeydown(event: KeyboardEvent): void {
    // This runs in the capture phase, before any page shortcut. A key pressed
    // while focus has slipped outside (to the page body, say) still belongs to
    // the dialog: nothing behind a modal may react to it.
    const target = event.target;
    if (!innermost() || (target instanceof Node && dialog?.contains(target)))
      return;
    event.stopPropagation();
    handleKey(event);
  }

  function dialogFocusin(event: FocusEvent): void {
    if (event.target instanceof HTMLElement) lastFocused = event.target;
  }

  function windowFocusin(event: FocusEvent): void {
    // Keep focus inside while open, for example after a control inside was
    // removed or a click outside (on a notification) took it, and put it back
    // where the user was rather than on the first field.
    if (!innermost() || !dialog) return;
    const target = event.target;
    if (!(target instanceof Node) || dialog.contains(target)) return;
    if (lastFocused?.isConnected && dialog.contains(lastFocused))
      lastFocused.focus();
    else focusStart();
  }

  function backdropPointerdown(event: PointerEvent): void {
    pressStartedOnBackdrop = event.target === event.currentTarget;
  }

  function backdropClick(event: MouseEvent): void {
    // A drag that starts inside the card (selecting text) and ends on the
    // backdrop is not a request to close.
    const onBackdrop =
      pressStartedOnBackdrop && event.target === event.currentTarget;
    pressStartedOnBackdrop = false;
    if (onBackdrop && closeOnBackdrop) requestClose("backdrop");
  }
</script>

<svelte:window onkeydowncapture={windowKeydown} onfocusin={windowFocusin} />

<div
  class="dialog-layer"
  class:dialog-dim={backdrop === "dim"}
  class:dialog-dark={backdrop === "dark"}
  class:dialog-top={align === "top"}
  role="presentation"
  onpointerdown={backdropPointerdown}
  onclick={backdropClick}
>
  <div
    class="dialog-box"
    data-dialog-box
    {role}
    aria-modal="true"
    aria-labelledby={labelledby}
    aria-label={labelledby ? undefined : label}
    aria-describedby={describedby}
    aria-busy={busy}
    tabindex="-1"
    bind:this={dialog}
    onkeydown={dialogKeydown}
    onfocusin={dialogFocusin}
  >
    {@render children()}
  </div>
</div>

<style>
  .dialog-layer {
    position: fixed;
    inset: 0;
    z-index: 80;
    display: grid;
    padding: max(1rem, env(safe-area-inset-top)) 1rem
      max(1rem, env(safe-area-inset-bottom));
    place-items: center;
    overflow: auto;
    overscroll-behavior: contain;
  }
  .dialog-dim {
    background: rgb(20 18 22 / 0.55);
    backdrop-filter: blur(3px);
  }
  .dialog-top {
    place-items: start center;
    padding-top: min(14vh, 8rem);
  }
  .dialog-dark {
    padding: 0;
    background: rgb(8 7 10 / 0.94);
  }
  @media (max-width: 560px) {
    .dialog-layer {
      padding: max(0.5rem, env(safe-area-inset-top)) 0.5rem
        max(0.5rem, env(safe-area-inset-bottom));
    }
    .dialog-top {
      padding-top: 1rem;
    }
  }
  .dialog-box {
    display: grid;
    width: 100%;
    place-items: center;
    /* Clicks beside the caller's card reach the backdrop. */
    pointer-events: none;
    outline: none;
  }
  .dialog-box > :global(*) {
    pointer-events: auto;
  }
</style>
