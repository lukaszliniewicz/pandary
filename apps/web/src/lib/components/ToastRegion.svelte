<script lang="ts">
  import CheckCircle2 from "@lucide/svelte/icons/check-circle-2";
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
  import Info from "@lucide/svelte/icons/info";
  import TriangleAlert from "@lucide/svelte/icons/triangle-alert";
  import X from "@lucide/svelte/icons/x";
  import { onMount } from "svelte";
  import {
    dismissToast,
    holdToast,
    releaseToast,
    toasts,
  } from "$lib/stores/toasts";
  import { t } from "$lib/i18n";

  let region = $state<HTMLDivElement>();
  const railProperty = "--notification-rail-height";

  // The shared Dialog puts role="dialog" on a wrapper; its card is what scrolls.
  function scrollViewport(dialog: HTMLElement): HTMLElement {
    const card = dialog.firstElementChild;
    return dialog.hasAttribute("data-dialog-box") && card instanceof HTMLElement
      ? card
      : dialog;
  }

  function measureRail(): void {
    const height = region?.getBoundingClientRect().height ?? 0;
    const root = document.documentElement;
    const value = height > 0 ? `${height}px` : "";
    if (root.style.getPropertyValue(railProperty) === value) return;

    // Keep an already visible control in view when reserving space shrinks a
    // scrolling dialog. Scroll its own viewport; never move keyboard focus.
    const anchors = Array.from(
      document.querySelectorAll<HTMLElement>(
        '[role="dialog"][aria-modal="true"]',
      ),
    ).map((modal) => {
      const dialog = scrollViewport(modal);
      const viewport = dialog.getBoundingClientRect();
      const controls = Array.from(
        dialog.querySelectorAll<HTMLElement>(
          "button, input, select, textarea, a[href]",
        ),
      );
      const control = controls.reverse().find((item) => {
        const rect = item.getBoundingClientRect();
        return (
          rect.height > 0 &&
          rect.top >= viewport.top &&
          rect.bottom <= viewport.bottom
        );
      });
      return { dialog, control };
    });
    if (value) root.style.setProperty(railProperty, value);
    else root.style.removeProperty(railProperty);
    for (const { dialog, control } of anchors) {
      if (!control) continue;
      const viewport = dialog.getBoundingClientRect();
      const rect = control.getBoundingClientRect();
      if (rect.bottom > viewport.bottom)
        dialog.scrollTop += rect.bottom - viewport.bottom + 8;
      else if (rect.top < viewport.top)
        dialog.scrollTop -= viewport.top - rect.top + 8;
    }
  }

  $effect(() => {
    // Structural changes reset the rail even in environments without an observer.
    if ($toasts.length === 0) {
      document.documentElement.style.removeProperty(railProperty);
    } else {
      measureRail();
    }
  });

  onMount(() => {
    const observer =
      typeof ResizeObserver === "undefined"
        ? null
        : new ResizeObserver(measureRail);
    if (region) observer?.observe(region);
    return () => {
      observer?.disconnect();
      document.documentElement.style.removeProperty(railProperty);
    };
  });
</script>

<div
  class="toast-region"
  bind:this={region}
  role="region"
  aria-live="polite"
  aria-label={t("Notifications")}
>
  {#each $toasts as toast (toast.id)}
    <div
      class:positive={toast.tone === "positive"}
      class:warning={toast.tone === "warning"}
      class:danger={toast.tone === "danger"}
      class="toast"
      role="group"
      aria-label={t("Notification")}
      onmouseenter={() => holdToast(toast.id)}
      onmouseleave={(event) => {
        if (!event.currentTarget.contains(document.activeElement))
          releaseToast(toast.id);
      }}
      onfocusin={() => holdToast(toast.id)}
      onfocusout={(event) => {
        const own = event.currentTarget;
        if (
          !own.contains(event.relatedTarget as Node | null) &&
          !own.matches(":hover")
        )
          releaseToast(toast.id);
      }}
    >
      {#if toast.tone === "positive"}<CheckCircle2 size={18} />
      {:else if toast.tone === "warning"}<TriangleAlert size={18} />
      {:else if toast.tone === "danger"}<CircleAlert size={18} />
      {:else}<Info size={18} />{/if}
      <span>{toast.message}</span>
      {#if toast.action}
        {@const action = toast.action}
        <button
          class="toast-action"
          type="button"
          onclick={() => {
            dismissToast(toast.id);
            action.run();
          }}>{action.label}</button
        >
      {/if}
      <button
        type="button"
        aria-label={t("Dismiss")}
        onclick={() => dismissToast(toast.id)}><X size={15} /></button
      >
    </div>
  {/each}
</div>

<style>
  .toast-region {
    position: fixed;
    right: 1rem;
    bottom: calc(1rem + env(safe-area-inset-bottom));
    z-index: 100;
    display: grid;
    width: min(24rem, calc(100vw - 2rem));
    gap: 0.55rem;
    max-height: min(25dvh, 12rem);
    overflow-y: auto;
    overscroll-behavior: contain;
    pointer-events: auto;
  }
  .toast {
    display: flex;
    align-items: center;
    gap: 0.65rem;
    padding: 0.8rem 0.9rem;
    border: 1px solid var(--line);
    border-radius: 0.8rem;
    background: var(--raised);
    box-shadow: var(--shadow-md);
    color: var(--ink);
    pointer-events: auto;
  }
  .toast > span {
    flex: 1;
    min-width: 0;
    overflow-wrap: anywhere;
    font-size: 0.82rem;
  }
  .toast > button {
    display: grid;
    flex: none;
    padding: 0.2rem;
    border: 0;
    background: transparent;
    color: inherit;
    cursor: pointer;
  }
  .toast > .toast-action {
    display: inline-flex;
    padding: 0.3rem 0.6rem;
    border: 1px solid currentColor;
    border-radius: 0.45rem;
    font: inherit;
    font-size: 0.76rem;
    font-weight: 700;
  }
  .toast > .toast-action:hover {
    background: color-mix(in srgb, currentColor 10%, transparent);
  }
  .toast.positive {
    border-color: color-mix(in srgb, var(--positive) 30%, var(--line));
    color: var(--positive);
  }
  .toast.warning {
    border-color: color-mix(in srgb, var(--warning) 30%, var(--line));
    color: var(--warning);
  }
  .toast.danger {
    border-color: color-mix(in srgb, var(--danger) 30%, var(--line));
    color: var(--danger);
  }

  /* Current modal shells share this semantic backdrop/dialog boundary. Reserving
     the measured rail keeps notifications clear of both short and scrolling forms. */
  :global(
    body:has(.toast-region > .toast)
      [role="presentation"]:has(> [role="dialog"][aria-modal="true"])
  ) {
    padding-bottom: calc(
      2rem + env(safe-area-inset-bottom) + var(--notification-rail-height, 0px)
    );
  }
  :global(
    body:has(.toast-region > .toast)
      [role="presentation"]
      > [role="dialog"][aria-modal="true"]:not([data-dialog-box])
  ),
  :global(
    body:has(.toast-region > .toast)
      [role="presentation"]
      > [role="dialog"][aria-modal="true"][data-dialog-box]
      > *
  ) {
    max-height: calc(
      100dvh - 3rem - env(safe-area-inset-bottom) -
        var(--notification-rail-height, 0px)
    );
    overflow-y: auto;
  }
</style>
