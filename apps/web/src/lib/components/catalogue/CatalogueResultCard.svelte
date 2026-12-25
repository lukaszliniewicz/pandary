<script lang="ts">
  import { recordTitle } from "$lib/recordTitle";
  import QuickLookButton from "$lib/components/QuickLookButton.svelte";
  import { resolve } from "$app/paths";
  import BookOpen from "@lucide/svelte/icons/book-open";
  import Box from "@lucide/svelte/icons/box";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import HandHelping from "@lucide/svelte/icons/hand-helping";
  import ShoppingCart from "@lucide/svelte/icons/shopping-cart";
  import ImageIcon from "@lucide/svelte/icons/image";
  import MapPin from "@lucide/svelte/icons/map-pin";
  import Wrench from "@lucide/svelte/icons/wrench";
  import MoreHorizontal from "@lucide/svelte/icons/more-horizontal";
  import { mediaUrl } from "$lib/api/client";
  import type { CatalogueResult } from "$lib/api/types";
  import { isLoanKey } from "$lib/loans";
  import { buyCount, isStockValue, readStock } from "$lib/stock";
  import { formatMoneyValue } from "$lib/money";
  import { partOf } from "$lib/parts";
  import { formatBreadcrumb, formatCode } from "$lib/recordCodes";
  import {
    endRecordDrag,
    recordDrag,
    startRecordDrag,
  } from "$lib/recordDrag.svelte";
  import type { MovableRecord } from "$lib/recordMoves";
  import { t } from "$lib/i18n";
  import { categoryName, kindName, propertyName } from "$lib/i18n/builtInNames";

  interface Props {
    result: CatalogueResult;
    view: "list" | "grid";
    /** Opens the record's actions at a viewport point; enables drag to move. */
    onmenu?: (x: number, y: number) => void;
    /** Enables selection: a tick box, Ctrl/⌘-click and Shift-click. */
    onselect?: (how: "toggle" | "range") => void;
    selected?: boolean;
    /** While anything is selected, a plain click selects instead of opening. */
    selecting?: boolean;
    /** The records a drag from this row carries; defaults to the row alone. */
    dragSet?: () => MovableRecord[];
  }

  const {
    result,
    view,
    onmenu,
    onselect,
    selected = false,
    selecting = false,
    dragSet,
  }: Props = $props();

  const displayTitle = $derived(
    recordTitle(result.title, kindName(result.kind.display_name)),
  );
  /** The photo the thumbnail shows: the one a photo search matched, else the cover. */
  const coverId = $derived(
    result.matched_media_id || result.representative_media_id || null,
  );

  /** What it is fitted in, for a part. */
  const fitted = $derived(partOf(result));
  const place = $derived(fitted ?? formatBreadcrumb(result.breadcrumb));
  /** Who has it now: the place only says where it belongs. */
  const lentTo = $derived(
    typeof result.attributes.lent_to === "string"
      ? result.attributes.lent_to
      : "",
  );

  const toBuy = $derived(buyCount(readStock(result.attributes)));

  const RECORD_STATES: Record<string, string> = {
    captured: t("Captured"),
    enriching: t("Enriching"),
    ready: t("Ready"),
    needs_review: t("Needs review"),
    archived: t("Archived"),
    active: t("Active"),
    deleted: t("Deleted"),
  };

  /** "needs_review" → "Needs review": sentence case, as the app writes. */
  function sentence(value: string): string {
    const text = value.replaceAll("_", " ");
    return text.charAt(0).toUpperCase() + text.slice(1);
  }

  function recordStateLabel(state: string): string {
    return RECORD_STATES[state] ?? state;
  }

  function value(value: unknown): string {
    const money = formatMoneyValue(value);
    if (money) return money;
    return typeof value === "string" ? value : JSON.stringify(value);
  }

  const dragged = $derived(
    recordDrag.records.some((record) => record.id === result.id),
  );

  function linkClick(event: MouseEvent): void {
    if (!onselect || event.button !== 0) return;
    if (event.shiftKey) {
      event.preventDefault();
      onselect("range");
    } else if (event.ctrlKey || event.metaKey || selecting) {
      event.preventDefault();
      onselect("toggle");
    }
  }

  function linkKeydown(event: KeyboardEvent): void {
    // Space ticks the focused row while selecting, as it would a tick box.
    if (!onselect || !selecting || event.key !== " ") return;
    event.preventDefault();
    onselect(event.shiftKey ? "range" : "toggle");
  }

  function categoryPath(
    value: CatalogueResult["taxonomy_paths"][number],
  ): string {
    return Array.isArray(value.full_path) && value.full_path.length
      ? value.full_path.map(categoryName).join(" / ")
      : value.stable_key || t("Unclassified");
  }
</script>

<div
  class:grid-view={view === "grid"}
  class:has-menu={Boolean(onmenu)}
  class:dragging={dragged}
  class:selectable={Boolean(onselect)}
  class:selected
  class:selecting
  class="result-row"
  role="presentation"
  oncontextmenu={(event) => {
    if (!onmenu || event.shiftKey) return;
    event.preventDefault();
    onmenu(event.clientX, event.clientY);
  }}
>
  {#if onselect}
    <label class="result-select" title={selected ? t("Deselect") : t("Select")}>
      <input
        type="checkbox"
        checked={selected}
        aria-label={t("Select {displayTitle}", { displayTitle })}
        onclick={(event) => onselect(event.shiftKey ? "range" : "toggle")}
      />
    </label>
  {/if}
  {#if coverId}
    <QuickLookButton
      class="result-quick-look"
      mediaId={coverId}
      title={displayTitle}
    />
  {/if}
  <a
    class="result-card card"
    href={resolve("/catalogue/[id]", { id: result.id })}
    aria-current={selected ? "true" : undefined}
    draggable={onmenu ? "true" : undefined}
    onclick={linkClick}
    onkeydown={linkKeydown}
    ondragstart={(event) => {
      if (!onmenu) return;
      startRecordDrag(
        event,
        dragSet?.() ?? {
          id: result.id,
          title: displayTitle,
          parentId: result.parent_id,
        },
      );
    }}
    ondragend={endRecordDrag}
  >
    <span class="result-media">
      {#if coverId}<img
          src={mediaUrl(coverId, "thumbnail")}
          alt=""
          loading="lazy"
        />
      {:else if result.kind.key === "book"}<BookOpen
          size={22}
        />{:else if result.kind.suggests_children}<Box
          size={22}
        />{:else}<ImageIcon size={22} />{/if}
    </span>
    <span class="result-copy">
      <span class="result-title"
        ><strong title={result.title || undefined}>{displayTitle}</strong
        >{#if result.code}<span
            class="chip result-code"
            title={t("Record code")}>{formatCode(result.code)}</span
          >{/if}<span
          class:warning={result.record_state === "needs_review"}
          class="status-pill">{recordStateLabel(result.record_state)}</span
        ></span
      >
      <small class="location" title={place}
        >{#if fitted}<Wrench size={13} />{:else}<MapPin size={13} />{/if}<span
          >{place}</span
        ></small
      >
      {#if lentTo}<small
          class="location lent"
          title={t("Lent to {lentTo}", { lentTo })}
          ><HandHelping size={13} /><span
            >{t("Lent to {lentTo}", { lentTo })}</span
          ></small
        >{/if}
      {#if toBuy}<small class="location lent"
          ><ShoppingCart size={13} /><span>{t("Buy {toBuy}", { toBuy })}</span
          ></small
        >{/if}
      {#if result.matched_former_code}<small class="former-code"
          >{t("Former code {formerCode}", {
            formerCode: result.matched_former_code,
          })}</small
        >{/if}
      {#if result.description}<span class="description"
          >{result.description}</span
        >{/if}
      {#if view === "list"}<span class="result-facets">
          {#each result.match_reasons.filter( (reason) => ["semantic_description", "semantic_photo", "similar_photo"].includes(reason) ) as reason (reason)}<span
              class="chip active"
              >{reason === "similar_photo"
                ? t("similar photo")
                : reason === "semantic_photo"
                  ? t("photo content")
                  : t("catalogue meaning")}</span
            >{/each}
          {#each Object.entries(result.attributes)
            .filter(([key, item]) => !isLoanKey(key) && !isStockValue(key, item))
            .slice(0, 4) as [key, item] (key)}<span class="chip"
              ><b>{propertyName(sentence(key))}</b>
              {value(item)}{result.attribute_units?.[key]
                ? ` ${result.attribute_units[key]}`
                : ""}</span
            >{/each}
          {#each result.taxonomy_paths.slice(0, 2) as path, index (path.id ?? path.stable_key ?? index)}<span
              class="chip active">{categoryPath(path)}</span
            >{/each}
        </span>{/if}
    </span>
    {#if !onmenu}<ChevronRight class="result-arrow" size={18} />{/if}
  </a>
  {#if onmenu}
    <button
      class="result-menu-button"
      type="button"
      aria-label={t("Actions for {displayTitle}", { displayTitle })}
      aria-haspopup="menu"
      onclick={(event) => {
        const anchor = event.currentTarget.getBoundingClientRect();
        onmenu(anchor.right - 200, anchor.bottom + 4);
      }}><MoreHorizontal size={18} /></button
    >
  {/if}
</div>

<style>
  .result-row {
    position: relative;
    min-width: 0;
  }
  .result-row.dragging {
    opacity: 0.55;
  }
  .result-select {
    position: absolute;
    z-index: 2;
    /* Tucked into the thumbnail's top corner. The list centres a 4.6rem
       thumbnail vertically; the grid puts it at the top. */
    top: calc(50% - 2.1rem);
    left: 0.95rem;
    display: grid;
    padding: 0.22rem;
    place-items: center;
    border-radius: 0.45rem;
    background: color-mix(in srgb, var(--paper) 86%, transparent);
    box-shadow: 0 1px 3px rgb(0 0 0 / 0.18);
    cursor: pointer;
    opacity: 0;
    transition: opacity 120ms ease;
  }
  .result-row:hover .result-select,
  .result-row:focus-within .result-select,
  .result-row.selecting .result-select,
  .result-row.selected .result-select {
    opacity: 1;
  }
  /* Its bottom corner, opposite the tick box. */
  .result-row :global(.result-quick-look) {
    position: absolute;
    z-index: 2;
    top: calc(50% + 0.35rem);
    left: 3.4rem;
    opacity: 0;
    transition: opacity 120ms ease;
  }
  .result-row:hover :global(.result-quick-look),
  .result-row:focus-within :global(.result-quick-look) {
    opacity: 1;
  }
  @media (hover: none) {
    .result-row :global(.result-quick-look) {
      opacity: 0.9;
    }
    /* A hidden tick box must not catch a tap meant for the record; on a
       touch screen selection starts from the Select button. */
    .result-row:not(.selecting):not(.selected) .result-select {
      pointer-events: none;
    }
  }
  .result-row.selected .result-card {
    border-color: color-mix(in srgb, var(--accent) 75%, var(--line));
    background: color-mix(in srgb, var(--accent-wash) 65%, var(--paper));
  }
  .result-row.selecting .result-card {
    cursor: default;
  }
  .result-row.has-menu:not(.grid-view) .result-card {
    padding-right: 3.1rem;
  }
  .result-menu-button {
    position: absolute;
    top: 50%;
    right: 0.6rem;
    display: grid;
    width: 2.1rem;
    height: 2.1rem;
    place-items: center;
    padding: 0;
    border: 1px solid transparent;
    border-radius: 0.55rem;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
    transform: translateY(-50%);
  }
  .result-menu-button:hover,
  .result-menu-button:focus-visible {
    border-color: var(--line);
    background: var(--raised);
    color: var(--ink);
  }
  .result-menu-button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  .grid-view .result-menu-button {
    top: 0.6rem;
    right: 0.6rem;
    border-color: var(--line);
    background: color-mix(in srgb, var(--paper) 88%, transparent);
    opacity: 0;
    transform: none;
  }
  .grid-view:hover .result-menu-button,
  .grid-view:focus-within .result-menu-button {
    opacity: 1;
  }
  @media (hover: none) {
    .grid-view .result-menu-button {
      opacity: 1;
    }
  }
  .result-card {
    display: flex;
    min-width: 0;
    align-items: center;
    gap: 0.9rem;
    padding: 0.75rem;
    transition:
      border-color 140ms ease,
      transform 140ms ease;
  }
  .result-card:hover {
    border-color: color-mix(in srgb, var(--accent) 35%, var(--line));
    transform: translateY(-1px);
  }
  .result-media {
    position: relative;
    display: grid;
    flex: 0 0 4.6rem;
    width: 4.6rem;
    height: 4.6rem;
    place-items: center;
    overflow: hidden;
    border-radius: 0.72rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  /* Taken out of the grid flow: a grid item's percentage size resolves
     against an auto track that a large photo would stretch, pushing the
     visible crop off centre. */
  .result-media img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
    object-position: center;
  }
  .result-copy {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    min-width: 0;
    flex: 1;
    gap: 0.25rem;
  }
  .result-title {
    display: flex;
    min-width: 0;
    align-items: center;
    gap: 0.55rem;
  }
  .result-title strong {
    flex: 0 1 auto;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .result-title .status-pill {
    flex-shrink: 0;
    min-height: 1.45rem;
    margin-left: auto;
    font-size: 0.66rem;
  }
  .result-code {
    flex-shrink: 0;
    min-height: 1.45rem;
    font-size: 0.66rem;
  }
  .former-code {
    color: var(--muted);
    font-size: 0.7rem;
  }
  .location {
    display: flex;
    align-items: center;
    gap: 0.3rem;
    color: var(--muted);
  }
  .location :global(svg) {
    flex-shrink: 0;
  }
  .location span {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .description {
    display: -webkit-box;
    overflow: hidden;
    color: var(--muted);
    font-size: 0.78rem;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    overflow-wrap: anywhere;
  }
  .result-facets {
    display: flex;
    flex-wrap: wrap;
    gap: 0.3rem;
    margin-top: 0.15rem;
  }
  .result-facets .chip {
    min-width: 0;
    max-width: 100%;
    overflow-wrap: anywhere;
    min-height: 1.45rem;
    font-size: 0.65rem;
  }
  .result-facets b {
    flex-shrink: 0;
    max-width: 100%;
    font-weight: 690;
  }
  :global(.result-arrow) {
    flex: 0 0 auto;
    color: var(--faint);
  }
  .grid-view .result-card {
    height: 100%;
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    align-content: start;
  }
  .grid-view .result-media {
    width: 100%;
    height: 10rem;
  }
  .grid-view .result-select {
    top: 0.95rem;
  }
  .grid-view :global(.result-quick-look) {
    top: 8.85rem;
    right: 0.95rem;
    left: auto;
  }
  .grid-view :global(.result-arrow) {
    display: none;
  }
  .grid-view .result-title {
    flex-wrap: wrap;
    margin-top: 0.2rem;
  }
  .grid-view .result-title strong {
    display: -webkit-box;
    flex-basis: 100%;
    white-space: normal;
    overflow-wrap: anywhere;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 3;
    line-clamp: 3;
  }
  .grid-view .result-title .status-pill {
    margin-left: 0;
  }
  @container (max-width: 38rem) {
    .result-media {
      flex-basis: 3.7rem;
      width: 3.7rem;
      height: 3.7rem;
    }
    .result-facets {
      display: none;
    }
  }
</style>
