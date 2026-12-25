<script lang="ts">
  import Plus from "@lucide/svelte/icons/plus";
  import { onDestroy, tick } from "svelte";

  interface AddOption {
    label: string;
    description?: string;
    onselect: () => void;
  }

  interface Props {
    /** What the button adds, e.g. "Add processing"; also its tooltip. */
    label: string;
    options: readonly AddOption[];
    disabled?: boolean;
  }

  const { label, options, disabled = false }: Props = $props();

  const menuId = `add-menu-${Math.random().toString(36).slice(2, 9)}`;
  let open = $state(false);
  // A menu opened by hovering closes when the pointer leaves; a click pins it.
  let openedBy: "hover" | "click" | "keyboard" = "click";
  let trigger = $state<HTMLButtonElement>();
  let menu = $state<HTMLDivElement>();
  let closeTimer: number | undefined;

  function items(): HTMLElement[] {
    return [
      ...(menu?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? []),
    ];
  }

  function canHover(): boolean {
    return window.matchMedia("(hover: hover) and (pointer: fine)").matches;
  }

  async function show(
    by: typeof openedBy,
    focus: "first" | "last" | null = null,
  ): Promise<void> {
    if (disabled) return;
    window.clearTimeout(closeTimer);
    openedBy = by;
    open = true;
    await tick();
    if (focus === "first") items()[0]?.focus();
    if (focus === "last") items().at(-1)?.focus();
  }

  function close(restoreFocus = false): void {
    window.clearTimeout(closeTimer);
    open = false;
    if (restoreFocus) trigger?.focus();
  }

  function pointerEnter(): void {
    window.clearTimeout(closeTimer);
    if (!open && canHover()) void show("hover");
  }

  function pointerLeave(): void {
    if (open && openedBy === "hover")
      closeTimer = window.setTimeout(() => close(), 220);
  }

  function triggerClick(): void {
    if (!open) void show("click");
    else if (openedBy === "hover") openedBy = "click";
    else close();
  }

  function triggerKeydown(event: KeyboardEvent): void {
    if (
      event.key === "ArrowDown" ||
      event.key === "Enter" ||
      event.key === " "
    ) {
      event.preventDefault();
      void show("keyboard", "first");
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      void show("keyboard", "last");
    } else if (event.key === "Escape" && open) {
      event.preventDefault();
      close();
    }
  }

  function menuKeydown(event: KeyboardEvent): void {
    const entries = items();
    const index = entries.indexOf(document.activeElement as HTMLElement);
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close(true);
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      entries[(index + step + entries.length) % entries.length]?.focus();
    } else if (event.key === "Home" || event.key === "End") {
      event.preventDefault();
      (event.key === "Home" ? entries[0] : entries.at(-1))?.focus();
    } else if (event.key === "Tab") {
      close();
    }
  }

  function choose(option: AddOption): void {
    close();
    option.onselect();
  }

  $effect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      const target = event.target as Node;
      if (!menu?.contains(target) && !trigger?.contains(target)) close();
    };
    window.addEventListener("pointerdown", outside, true);
    return () => window.removeEventListener("pointerdown", outside, true);
  });

  onDestroy(() => window.clearTimeout(closeTimer));
</script>

<div
  class="add-menu"
  role="presentation"
  onmouseenter={pointerEnter}
  onmouseleave={pointerLeave}
>
  <button
    class="button small primary icon-only"
    type="button"
    aria-label={label}
    title={open ? undefined : label}
    aria-haspopup="menu"
    aria-expanded={open}
    aria-controls={open ? menuId : undefined}
    {disabled}
    bind:this={trigger}
    onclick={triggerClick}
    onkeydown={triggerKeydown}><Plus size={17} /></button
  >
  {#if open}
    <div
      class="add-menu-list"
      id={menuId}
      role="menu"
      tabindex="-1"
      aria-label={label}
      bind:this={menu}
      onkeydown={menuKeydown}
    >
      {#each options as option (option.label)}
        <button role="menuitem" type="button" onclick={() => choose(option)}>
          <strong>{option.label}</strong>
          {#if option.description}<small>{option.description}</small>{/if}
        </button>
      {/each}
    </div>
  {/if}
</div>

<style>
  .add-menu {
    position: relative;
    display: inline-flex;
  }
  .add-menu-list {
    position: absolute;
    z-index: 60;
    top: calc(100% + 0.35rem);
    right: 0;
    display: grid;
    width: max-content;
    min-width: 14rem;
    max-width: min(22rem, calc(100vw - 2rem));
    padding: 0.3rem;
    border: 1px solid var(--line);
    border-radius: 0.7rem;
    background: var(--paper);
    box-shadow: var(--shadow-md);
  }
  /* Bridges the gap under the button, so moving down keeps the menu open. */
  .add-menu-list::before {
    position: absolute;
    right: 0;
    bottom: 100%;
    left: 0;
    height: 0.45rem;
    content: "";
  }
  .add-menu-list [role="menuitem"] {
    display: grid;
    gap: 0.1rem;
    padding: 0.5rem 0.7rem;
    border: 0;
    border-radius: 0.45rem;
    background: transparent;
    color: var(--ink);
    cursor: pointer;
    font: inherit;
    text-align: left;
  }
  .add-menu-list [role="menuitem"]:hover,
  .add-menu-list [role="menuitem"]:focus-visible {
    background: var(--accent-wash);
  }
  /* The tint alone is too faint to find the keyboard's place in the menu. */
  .add-menu-list [role="menuitem"]:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  .add-menu-list strong {
    font-size: 0.82rem;
    font-weight: 650;
  }
  .add-menu-list small {
    color: var(--muted);
    font-size: 0.72rem;
    line-height: 1.35;
  }
</style>
