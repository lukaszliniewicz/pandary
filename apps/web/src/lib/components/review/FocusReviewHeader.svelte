<script lang="ts">
  import ArrowLeft from "@lucide/svelte/icons/arrow-left";
  import ChevronLeft from "@lucide/svelte/icons/chevron-left";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import Keyboard from "@lucide/svelte/icons/keyboard";
  import Maximize2 from "@lucide/svelte/icons/maximize-2";
  import Minimize2 from "@lucide/svelte/icons/minimize-2";
  import RefreshCw from "@lucide/svelte/icons/refresh-cw";
  import X from "@lucide/svelte/icons/x";
  import { resolve } from "$app/paths";
  import type { Snippet } from "svelte";
  import type { FocusReviewFilter } from "$lib/api/types";
  import { t } from "$lib/i18n";

  /** Focus over a page of Find results rather than a review queue. */
  export interface FocusFindSource {
    label: string;
    /** Find's query string, without the leading "?". */
    search: string;
  }

  interface Props {
    filter: FocusReviewFilter;
    filterLabel: (filter: FocusReviewFilter) => string;
    findSource?: FocusFindSource | null;
    loading: boolean;
    busy: boolean;
    viewport: boolean;
    helpOpen: boolean;
    /** One-based position of the current slide, or 0 when there is none. */
    position: number;
    /** The total as shown, for example "87" or "20+"; empty when unknown. */
    totalLabel: string;
    canPrevious: boolean;
    canNext: boolean;
    primary?: Snippet;
    onprevious: () => void;
    onnext: () => void;
    onrefresh: () => void;
    onviewporttoggle: () => void;
    onexit: () => void;
    onfilterchange: (filter: FocusReviewFilter) => void;
    onhelptoggle: (open: boolean) => void;
  }

  const {
    filter,
    filterLabel,
    findSource = null,
    loading,
    busy,
    viewport,
    helpOpen,
    position,
    totalLabel,
    canPrevious,
    canNext,
    primary,
    onprevious,
    onnext,
    onrefresh,
    onviewporttoggle,
    onexit,
    onfilterchange,
    onhelptoggle,
  }: Props = $props();
  const filters: readonly FocusReviewFilter[] = [
    "later",
    "needs_review",
    "all_editable",
  ];
  const filterHints: Record<FocusReviewFilter, string> = {
    later: t("Captures saved for Later: add a note if it helps, then classify"),
    needs_review: t("Records with suggestions waiting"),
    all_editable: t("Every catalogued record next to its evidence"),
  };
</script>

<header class="focus-bar">
  <div class="focus-bar-start">
    <button
      class="focus-icon-button"
      type="button"
      onclick={onexit}
      aria-label={t("Leave Focus")}
      title={t("Leave Focus (Esc)")}
      aria-keyshortcuts="Escape"
      disabled={busy}
    >
      <X size={17} />
    </button>
    {#if findSource}
      <a
        class="focus-source"
        href={resolve(`/catalogue?${findSource.search}`)}
        title={t("Back to Find")}
        ><ArrowLeft size={15} /><span>{findSource.label}</span></a
      >
    {:else}
      <div
        class="focus-filter-tabs"
        role="group"
        aria-label={t("Focus review filter")}
      >
        {#each filters as option (option)}
          <button
            class:active={filter === option}
            type="button"
            aria-pressed={filter === option}
            title={filterHints[option]}
            disabled={busy}
            onclick={() => onfilterchange(option)}>{filterLabel(option)}</button
          >
        {/each}
      </div>
    {/if}
  </div>

  <div
    class="focus-bar-nav"
    aria-label={t("Move between records")}
    role="group"
  >
    <button
      class="focus-icon-button"
      type="button"
      onclick={onprevious}
      disabled={busy || !canPrevious}
      aria-label={t("Previous record")}
      title={t("Previous record (← or K)")}
      aria-keyshortcuts="ArrowLeft K"
    >
      <ChevronLeft size={18} />
    </button>
    <p class="focus-counter" aria-live="polite" aria-atomic="true">
      {#if position > 0}
        <strong>{position}</strong>{#if totalLabel}<span
            >{t("of {totalLabel}", { totalLabel })}</span
          >{/if}
      {:else}<span>{t("No records")}</span>{/if}
    </p>
    <button
      class="focus-icon-button"
      type="button"
      onclick={onnext}
      disabled={busy || !canNext}
      aria-label={t("Next record")}
      title={t("Next record (→ or J)")}
      aria-keyshortcuts="ArrowRight J"
    >
      <ChevronRight size={18} />
    </button>
  </div>

  <div class="focus-bar-end">
    {@render primary?.()}
    <button
      class="focus-icon-button focus-refresh"
      type="button"
      onclick={onrefresh}
      disabled={loading || busy}
      aria-label={t("Refresh")}
      title={t("Refresh")}
    >
      <RefreshCw size={16} />
    </button>
    <details class="focus-shortcuts" bind:open={() => helpOpen, onhelptoggle}>
      <summary
        class="focus-icon-button"
        aria-label={t("Keyboard shortcuts")}
        title={t("Keyboard shortcuts")}><Keyboard size={17} /></summary
      >
      <div class="focus-shortcut-panel" id="focus-shortcuts">
        <dl>
          <div>
            <dt>
              <kbd>←</kbd> <kbd>→</kbd>
              {t("or")} <kbd>K</kbd> <kbd>J</kbd>
            </dt>
            <dd>{t("Previous or next record")}</dd>
          </div>
          <div>
            <dt><kbd>{t("Space")}</kbd></dt>
            <dd>{t("Enlarge the photo")}</dd>
          </div>
          <div>
            <dt><kbd>{t("E")}</kbd></dt>
            <dd>{t("Edit the title")}</dd>
          </div>
          <div>
            <dt><kbd>{t("N")}</kbd></dt>
            <dd>{t("Write a note for classification")}</dd>
          </div>
          <div>
            <dt><kbd>{t("R")}</kbd></dt>
            <dd>{t("Record or stop a voice note (Later)")}</dd>
          </div>
          <div>
            <dt><kbd>{t("Enter")}</kbd></dt>
            <dd>{t("Classify and move on (Later)")}</dd>
          </div>
          <div>
            <dt><kbd>{t("A")}</kbd></dt>
            <dd>{t("Accept every suggestion and move on")}</dd>
          </div>
          <div>
            <dt><kbd>{t("Esc")}</kbd></dt>
            <dd>{t("Cancel an edit, close this, or leave Focus")}</dd>
          </div>
        </dl>
        <p>{t("Shortcuts work while no text field or control has focus.")}</p>
      </div>
    </details>
    <button
      class="focus-icon-button focus-viewport-toggle"
      type="button"
      onclick={onviewporttoggle}
      aria-pressed={viewport}
      aria-label={viewport ? t("Show the sidebar") : t("Use the whole window")}
      title={viewport ? t("Show the sidebar") : t("Use the whole window")}
      disabled={busy}
    >
      {#if viewport}<Minimize2 size={16} />{:else}<Maximize2 size={16} />{/if}
    </button>
  </div>
</header>

<style>
  /*
   * Start and end share the free space equally, so the record navigation sits
   * in the middle, but neither shrinks below its contents: a long action
   * pushes the navigation aside instead of covering it.
   */
  .focus-bar {
    display: flex;
    flex: 0 0 auto;
    align-items: center;
    gap: 0.75rem;
    min-height: 3.25rem;
    padding: 0.45rem clamp(0.6rem, 1.4vw, 1.1rem);
    border-bottom: 1px solid var(--line);
    background: var(--paper);
  }
  .focus-bar-start,
  .focus-bar-end,
  .focus-bar-nav {
    display: flex;
    align-items: center;
    gap: 0.35rem;
  }
  .focus-bar-start,
  .focus-bar-end {
    flex: 1 1 0;
  }
  .focus-bar-nav {
    flex: none;
  }
  .focus-bar-end {
    justify-content: safe flex-end;
  }
  .focus-bar-start {
    gap: 0.6rem;
  }
  .focus-bar-end :global(.button) {
    min-height: 2.1rem;
    white-space: nowrap;
  }
  .focus-icon-button {
    display: inline-grid;
    flex: 0 0 auto;
    place-items: center;
    width: 2.1rem;
    height: 2.1rem;
    padding: 0;
    border: 1px solid transparent;
    border-radius: 0.55rem;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
    list-style: none;
  }
  .focus-icon-button:hover:not(:disabled) {
    border-color: var(--line);
    background: var(--raised);
    color: var(--ink);
  }
  .focus-icon-button:disabled {
    cursor: default;
    opacity: 0.38;
  }
  .focus-icon-button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  .focus-counter {
    display: inline-flex;
    align-items: baseline;
    justify-content: center;
    gap: 0.3em;
    min-width: 5.5rem;
    margin: 0;
    color: var(--muted);
    font-size: 0.78rem;
    font-variant-numeric: tabular-nums;
    text-align: center;
    white-space: nowrap;
  }
  .focus-counter strong {
    color: var(--ink);
    font-size: 0.9rem;
  }
  .focus-source {
    display: inline-flex;
    align-items: center;
    gap: 0.4rem;
    min-width: 0;
    min-height: 2.1rem;
    padding: 0 0.7rem;
    border: 1px solid var(--line);
    border-radius: 999px;
    background: var(--raised);
    color: var(--ink);
    font-size: 0.76rem;
    font-weight: 650;
    text-decoration: none;
  }
  .focus-source span {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .focus-source:hover {
    border-color: color-mix(in srgb, var(--accent) 55%, var(--line));
  }
  .focus-filter-tabs {
    display: inline-flex;
    flex: 0 1 auto;
    align-items: center;
    gap: 0.15rem;
    min-width: 0;
    padding: 0.18rem;
    overflow-x: auto;
    border: 1px solid var(--line);
    border-radius: 999px;
    background: var(--raised);
    scrollbar-width: none;
  }
  .focus-filter-tabs button {
    flex: 0 0 auto;
    min-height: 1.8rem;
    padding: 0 0.8rem;
    border: 0;
    border-radius: 999px;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
    font: inherit;
    font-size: 0.74rem;
    font-weight: 700;
    white-space: nowrap;
  }
  .focus-filter-tabs button:hover:not(:disabled) {
    color: var(--ink);
  }
  .focus-filter-tabs button.active {
    background: var(--accent-wash);
    box-shadow: inset 0 0 0 1px
      color-mix(in srgb, var(--accent) 55%, transparent);
    color: var(--accent-ink);
  }
  .focus-filter-tabs button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  .focus-shortcuts {
    position: relative;
  }
  .focus-shortcuts summary::-webkit-details-marker {
    display: none;
  }
  .focus-shortcuts[open] summary {
    border-color: var(--line);
    background: var(--raised);
    color: var(--ink);
  }
  .focus-shortcut-panel {
    position: absolute;
    z-index: 40;
    top: calc(100% + 0.4rem);
    right: 0;
    width: min(24rem, calc(100vw - 2rem));
    padding: 0.85rem 0.95rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
    background: var(--paper);
    box-shadow: var(--shadow-md, var(--shadow-sm));
    font-size: 0.75rem;
  }
  .focus-shortcut-panel dl {
    display: grid;
    gap: 0.45rem;
    margin: 0;
  }
  .focus-shortcut-panel dl > div {
    display: grid;
    grid-template-columns: 8.4rem minmax(0, 1fr);
    align-items: baseline;
    gap: 0.6rem;
  }
  .focus-shortcut-panel dt {
    color: var(--muted);
    white-space: nowrap;
  }
  .focus-shortcut-panel dd {
    margin: 0;
    color: var(--ink);
  }
  .focus-shortcut-panel kbd {
    display: inline-block;
    min-width: 1.45rem;
    padding: 0.05rem 0.35rem;
    border: 1px solid var(--line);
    border-bottom-width: 2px;
    border-radius: 0.3rem;
    background: var(--raised);
    color: var(--ink);
    font: inherit;
    font-size: 0.68rem;
    font-weight: 700;
    text-align: center;
  }
  .focus-shortcut-panel p {
    margin: 0.7rem 0 0;
    color: var(--muted);
    font-size: 0.68rem;
  }
  /* Two rows: filters above, record navigation and actions below. */
  @container focus-review (max-width: 58rem) {
    .focus-bar {
      flex-wrap: wrap;
      row-gap: 0.45rem;
    }
    .focus-bar-start {
      flex: 1 0 100%;
    }
    .focus-bar-end {
      min-width: 0;
    }
    .focus-counter {
      min-width: 3.4rem;
    }
  }
  @container focus-review (max-width: 45rem) {
    .focus-viewport-toggle,
    .focus-shortcuts {
      display: none;
    }
  }
  @container focus-review (max-width: 30rem) {
    .focus-refresh {
      display: none;
    }
  }
</style>
