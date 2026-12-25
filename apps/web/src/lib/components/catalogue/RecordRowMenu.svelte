<script lang="ts">
  import { resolve } from "$app/paths";
  import { onMount } from "svelte";
  import ExternalLink from "@lucide/svelte/icons/external-link";
  import FolderInput from "@lucide/svelte/icons/folder-input";
  import HandHelping from "@lucide/svelte/icons/hand-helping";
  import SquareArrowOutUpRight from "@lucide/svelte/icons/square-arrow-out-up-right";
  import SquareCheck from "@lucide/svelte/icons/square-check";
  import Trash2 from "@lucide/svelte/icons/trash-2";
  import { t } from "$lib/i18n";

  interface Props {
    /** Viewport point the menu opens from (the pointer or the ⋯ button). */
    x: number;
    y: number;
    title: string;
    recordId: string;
    /**
     * How many records the menu acts on: the whole selection when this row is
     * part of it, otherwise just the row.
     */
    count?: number;
    /** Whether the row is selected; offers Select or Deselect when given. */
    selected?: boolean;
    ontoggleselect?: () => void;
    /** Receives the element to refocus once the move dialog closes. */
    onmove: (returnFocus: HTMLElement | null) => void;
    /** Lends what the menu acts on; left out when it cannot be lent. */
    onlend?: (returnFocus: HTMLElement | null) => void;
    /** Receives the element to refocus once the delete dialog closes. */
    ondelete?: (returnFocus: HTMLElement | null) => void;
    onclose: () => void;
  }

  const {
    x,
    y,
    title,
    recordId,
    count = 1,
    selected,
    ontoggleselect,
    onmove,
    onlend,
    ondelete,
    onclose,
  }: Props = $props();

  let menu = $state<HTMLDivElement>();
  let left = $state(0);
  let top = $state(0);
  const returnFocus =
    typeof document === "undefined"
      ? null
      : (document.activeElement as HTMLElement | null);

  function items(): HTMLElement[] {
    return [
      ...(menu?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? []),
    ];
  }

  function close(restoreFocus = true): void {
    onclose();
    if (restoreFocus) returnFocus?.focus?.();
  }

  onMount(() => {
    // Open where asked, but never past the viewport edges.
    const rect = menu?.getBoundingClientRect();
    const width = rect?.width ?? 200;
    const height = rect?.height ?? 120;
    left = Math.max(8, Math.min(x, window.innerWidth - width - 8));
    top = Math.max(8, Math.min(y, window.innerHeight - height - 8));
    items()[0]?.focus();
    const outside = (event: PointerEvent) => {
      if (!menu?.contains(event.target as Node)) close(false);
    };
    const dismiss = () => close(false);
    window.addEventListener("pointerdown", outside, true);
    window.addEventListener("resize", dismiss);
    window.addEventListener("scroll", dismiss, true);
    return () => {
      window.removeEventListener("pointerdown", outside, true);
      window.removeEventListener("resize", dismiss);
      window.removeEventListener("scroll", dismiss, true);
    };
  });

  function keydown(event: KeyboardEvent): void {
    const entries = items();
    const index = entries.indexOf(document.activeElement as HTMLElement);
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close();
    } else if (event.key === "Tab") {
      // Hand focus back to the trigger so Tab carries on from there, not
      // from the top of the page once the menu is gone.
      close();
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      entries[(index + step + entries.length) % entries.length]?.focus();
    } else if (event.key === "Home" || event.key === "End") {
      event.preventDefault();
      (event.key === "Home" ? entries[0] : entries.at(-1))?.focus();
    }
  }
</script>

<div
  class="row-menu"
  role="menu"
  tabindex="-1"
  aria-label={t("Actions for {title}", { title })}
  style:left={`${left}px`}
  style:top={`${top}px`}
  bind:this={menu}
  onkeydown={keydown}
>
  <button
    role="menuitem"
    type="button"
    onclick={() => {
      // Hand the record over before closing clears the menu's row. The menu
      // item is about to vanish, so the dialog returns focus to the trigger.
      onmove(returnFocus);
      onclose();
    }}
    ><FolderInput size={16} />
    {count > 1
      ? t("Move {count} selected to…", { count })
      : t("Move to…")}</button
  >
  {#if onlend}
    <button
      role="menuitem"
      type="button"
      onclick={() => {
        onlend(returnFocus);
        onclose();
      }}
      ><HandHelping size={16} />
      {count > 1 ? t("Lend {count} selected…", { count }) : t("Lend…")}</button
    >
  {/if}
  {#if ontoggleselect}
    <button
      role="menuitem"
      type="button"
      onclick={() => {
        ontoggleselect();
        close();
      }}
      ><SquareCheck size={16} />
      {selected ? t("Deselect") : t("Select")}</button
    >
  {/if}
  <a
    role="menuitem"
    href={resolve("/catalogue/[id]", { id: recordId })}
    onclick={() => close(false)}
    ><SquareArrowOutUpRight size={16} /> {t("Open")}</a
  >
  <a
    role="menuitem"
    href={resolve("/catalogue/[id]", { id: recordId })}
    target="_blank"
    rel="noopener"
    onclick={() => close(false)}
    ><ExternalLink size={16} /> {t("Open in a new tab")}</a
  >
  {#if ondelete}
    <div class="menu-separator" role="separator"></div>
    <button
      class="danger"
      role="menuitem"
      type="button"
      onclick={() => {
        ondelete(returnFocus);
        onclose();
      }}
      ><Trash2 size={16} />
      {count > 1
        ? t("Delete {count} selected…", { count })
        : t("Delete…")}</button
    >
  {/if}
</div>

<style>
  .row-menu {
    position: fixed;
    z-index: 90;
    display: grid;
    min-width: 12.5rem;
    padding: 0.3rem;
    border: 1px solid var(--line);
    border-radius: 0.7rem;
    background: var(--paper);
    box-shadow: var(--shadow-md);
  }
  .row-menu [role="menuitem"] {
    display: flex;
    align-items: center;
    gap: 0.6rem;
    min-height: 2.25rem;
    padding: 0 0.7rem;
    border: 0;
    border-radius: 0.45rem;
    background: transparent;
    color: var(--ink);
    cursor: pointer;
    font: inherit;
    font-size: 0.82rem;
    text-align: left;
    text-decoration: none;
  }
  .row-menu [role="menuitem"]:hover,
  .row-menu [role="menuitem"]:focus-visible {
    background: var(--accent-wash);
  }
  /* The tint alone is too faint to find the keyboard's place in the menu. */
  .row-menu [role="menuitem"]:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  .row-menu [role="menuitem"] :global(svg) {
    flex-shrink: 0;
    color: var(--muted);
  }
  .row-menu [role="menuitem"].danger,
  .row-menu [role="menuitem"].danger :global(svg) {
    color: var(--danger);
  }
  .row-menu [role="menuitem"].danger:hover,
  .row-menu [role="menuitem"].danger:focus-visible {
    background: var(--danger-wash);
  }
  .menu-separator {
    height: 1px;
    margin: 0.25rem 0.35rem;
    background: var(--line);
  }
</style>
