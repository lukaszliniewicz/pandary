<script lang="ts">
  import { SvelteSet } from "svelte/reactivity";
  import Box from "@lucide/svelte/icons/box";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import House from "@lucide/svelte/icons/house";
  import Inbox from "@lucide/svelte/icons/inbox";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import PanelRightClose from "@lucide/svelte/icons/panel-right-close";
  import PanelRightOpen from "@lucide/svelte/icons/panel-right-open";
  import type { LocationNode } from "$lib/api/types";
  import { formatCode } from "$lib/recordCodes";
  import {
    canMoveAllInto,
    placeName,
    type MovableRecord,
  } from "$lib/recordMoves";
  import {
    endRecordDrag,
    isRecordDrag,
    recordDrag,
    startRecordDrag,
  } from "$lib/recordDrag.svelte";
  import { locale, t } from "$lib/i18n";

  interface Props {
    nodes: readonly LocationNode[];
    roots: readonly string[];
    loading: boolean;
    collapsed: boolean;
    /** The place the catalogue is filtered to, if any. */
    activeId: string | null;
    looseActive: boolean;
    oncollapse: (collapsed: boolean) => void;
    onselect: (id: string | null) => void;
    onselectloose: () => void;
    ondrop: (records: MovableRecord[], destinationId: string | null) => void;
  }

  const {
    nodes,
    roots,
    loading,
    collapsed,
    activeId,
    looseActive,
    oncollapse,
    onselect,
    onselectloose,
    ondrop,
  }: Props = $props();

  const LOOSE = "loose";
  const expanded = new SvelteSet<string>();
  let dropTarget = $state<string | null>(null);
  let openTimer: number | undefined;

  const byId = $derived(new Map(nodes.map((node) => [node.id, node])));
  const childrenOf = $derived.by(() => {
    // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Scratch lookup rebuilt by $derived.
    const children = new Map<string, LocationNode[]>();
    // Every node the tree endpoint returns stays, including a demoted record
    // that still holds things, so its contents remain reachable; only drops
    // are limited to real containers.
    for (const node of nodes) {
      if (!node.parent_id) continue;
      children.set(node.parent_id, [
        ...(children.get(node.parent_id) ?? []),
        node,
      ]);
    }
    for (const list of children.values())
      list.sort((left, right) =>
        placeName(left).localeCompare(placeName(right), locale()),
      );
    return children;
  });
  const rootNodes = $derived(
    roots
      .map((id) => byId.get(id))
      .filter((node): node is LocationNode => Boolean(node)),
  );

  let seeded = false;
  $effect(() => {
    // Open the roots and their rooms once; later refreshes keep your choices.
    if (seeded || !rootNodes.length) return;
    seeded = true;
    for (const node of rootNodes) {
      expanded.add(node.id);
      for (const child of childrenOf.get(node.id) ?? []) expanded.add(child.id);
    }
  });

  $effect(() => {
    // Keep the way down to the filtered place open.
    let current = activeId ? byId.get(activeId) : undefined;
    const seen: string[] = [];
    while (current?.parent_id && !seen.includes(current.id)) {
      seen.push(current.id);
      expanded.add(current.parent_id);
      current = byId.get(current.parent_id);
    }
  });

  $effect(() => {
    // A drag cancelled with Escape or dropped elsewhere leaves no highlight.
    if (recordDrag.current) return;
    dropTarget = null;
    window.clearTimeout(openTimer);
  });

  $effect(() => () => window.clearTimeout(openTimer));

  function toggle(id: string): void {
    if (expanded.has(id)) expanded.delete(id);
    else expanded.add(id);
  }

  function accepts(destinationId: string | null): boolean {
    return canMoveAllInto(nodes, recordDrag.records, destinationId);
  }

  function isDragged(id: string): boolean {
    return recordDrag.records.some((record) => record.id === id);
  }

  function dragOver(event: DragEvent, destinationId: string | null): void {
    if (!isRecordDrag(event) || !accepts(destinationId)) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
    const key = destinationId ?? LOOSE;
    if (dropTarget === key) return;
    dropTarget = key;
    window.clearTimeout(openTimer);
    // Hovering a closed branch opens it, so deep places stay reachable.
    if (destinationId && !expanded.has(destinationId))
      openTimer = window.setTimeout(() => expanded.add(destinationId), 650);
  }

  function dragLeave(event: DragEvent, destinationId: string | null): void {
    const row = event.currentTarget as HTMLElement;
    const related = event.relatedTarget as Node | null;
    if (related ? row.contains(related) : pointerInside(event, row)) return;
    if (dropTarget === (destinationId ?? LOOSE)) dropTarget = null;
    window.clearTimeout(openTimer);
  }

  /** Some browsers omit relatedTarget on drag events; fall back to geometry. */
  function pointerInside(event: DragEvent, row: HTMLElement): boolean {
    const box = row.getBoundingClientRect();
    return (
      event.clientX > box.left &&
      event.clientX < box.right &&
      event.clientY > box.top &&
      event.clientY < box.bottom
    );
  }

  function drop(event: DragEvent, destinationId: string | null): void {
    const records = [...recordDrag.records];
    dropTarget = null;
    window.clearTimeout(openTimer);
    if (!records.length || !accepts(destinationId)) return;
    event.preventDefault();
    endRecordDrag();
    ondrop(records, destinationId);
  }
</script>

{#snippet branch(list: LocationNode[], depth: number)}
  {#each list as node (node.id)}
    {@const children = childrenOf.get(node.id) ?? []}
    {@const open = expanded.has(node.id)}
    <li>
      <div
        class="tree-row"
        class:active={activeId === node.id}
        class:drop-target={dropTarget === node.id}
        class:dragging={isDragged(node.id)}
        style:--depth={depth}
        role="presentation"
        draggable="true"
        ondragstart={(event) =>
          startRecordDrag(event, {
            id: node.id,
            title: placeName(node),
            parentId: node.parent_id,
          })}
        ondragend={endRecordDrag}
        ondragover={(event) => dragOver(event, node.id)}
        ondragleave={(event) => dragLeave(event, node.id)}
        ondrop={(event) => drop(event, node.id)}
      >
        {#if children.length}
          <button
            class="tree-toggle"
            type="button"
            aria-expanded={open}
            aria-label={open
              ? t("Collapse {place}", { place: placeName(node) })
              : t("Expand {place}", { place: placeName(node) })}
            onclick={() => toggle(node.id)}
            ><ChevronRight class={open ? "open" : ""} size={14} /></button
          >
        {:else}
          <span class="tree-toggle-spacer"></span>
        {/if}
        <button
          class="tree-label"
          type="button"
          aria-current={activeId === node.id ? "true" : undefined}
          title={t("Show what is in {node}", { node: placeName(node) })}
          onclick={() => onselect(activeId === node.id ? null : node.id)}
        >
          {#if node.kind.is_structural}<House size={14} />{:else}<Box
              size={14}
            />{/if}
          <span class="tree-name" title={placeName(node)}
            >{placeName(node)}</span
          >
          {#if node.code}<span class="tree-code">{formatCode(node.code)}</span
            >{/if}
        </button>
      </div>
      {#if open && children.length}
        <ul>{@render branch(children, depth + 1)}</ul>
      {/if}
    </li>
  {/each}
{/snippet}

{#if collapsed}
  <aside class="place-tree collapsed" aria-label={t("Places")}>
    <button
      class="panel-toggle"
      type="button"
      aria-label={t("Show places")}
      title={t("Show places")}
      onclick={() => oncollapse(false)}><PanelRightOpen size={18} /></button
    >
  </aside>
{:else}
  <aside class="place-tree" aria-labelledby="place-tree-title">
    <header class="tree-header">
      <h2 id="place-tree-title">{t("Places")}</h2>
      <button
        class="panel-toggle"
        type="button"
        aria-label={t("Hide places")}
        title={t("Hide places")}
        onclick={() => oncollapse(true)}><PanelRightClose size={18} /></button
      >
    </header>
    <p class="tree-hint">
      {recordDrag.records.length === 1
        ? t("Drop “{title}” on a place or box.", {
            title: recordDrag.records[0]!.title,
          })
        : recordDrag.records.length
          ? t(
              "Drop {count, plural, one {# record} other {# records}} on a place or box.",
              { count: recordDrag.records.length },
            )
          : t("Choose a place to filter. Drag records here to move them.")}
    </p>
    {#if loading && !nodes.length}
      <p class="tree-hint">
        <LoaderCircle class="spin" size={14} />
        {t("Loading…")}
      </p>
    {:else}
      <ul class="tree-root">{@render branch(rootNodes, 0)}</ul>
      <div
        class="tree-row tree-loose"
        class:active={looseActive}
        class:drop-target={dropTarget === LOOSE}
        role="presentation"
        ondragover={(event) => dragOver(event, null)}
        ondragleave={(event) => dragLeave(event, null)}
        ondrop={(event) => drop(event, null)}
      >
        <span class="tree-toggle-spacer"></span>
        <button
          class="tree-label"
          type="button"
          aria-current={looseActive ? "true" : undefined}
          onclick={onselectloose}
          ><Inbox size={14} /><span class="tree-name"
            >{t("Loose / unassigned")}</span
          ></button
        >
      </div>
    {/if}
  </aside>
{/if}

<style>
  .place-tree {
    position: sticky;
    top: 1rem;
    display: grid;
    /* minmax(0, …) lets long names shrink to an ellipsis instead of
       widening the column past the panel. */
    grid-template-columns: minmax(0, 1fr);
    align-content: start;
    gap: 0.35rem;
    width: 16.5rem;
    max-height: calc(100dvh - 7rem);
    padding: 0.75rem 0.5rem 0.75rem 0.65rem;
    overflow: hidden auto;
    border: 1px solid var(--line);
    border-radius: 0.9rem;
    background: var(--paper);
    overscroll-behavior: contain;
    /* The scrollbar shows only while the pointer or focus is in the panel. */
    scrollbar-color: transparent transparent;
    scrollbar-gutter: stable;
    scrollbar-width: thin;
    transition: scrollbar-color 160ms ease;
  }
  .place-tree:hover,
  .place-tree:focus-within {
    scrollbar-color: var(--line-strong) transparent;
  }
  .place-tree.collapsed {
    width: auto;
    padding: 0;
    overflow: visible;
    border: 0;
    background: transparent;
  }
  .panel-toggle {
    display: grid;
    width: 2rem;
    height: 2rem;
    padding: 0;
    place-items: center;
    border: 0;
    border-radius: 0.5rem;
    background: transparent;
    color: var(--faint);
    cursor: pointer;
    transition: color 120ms ease;
  }
  .panel-toggle:hover {
    color: var(--ink);
  }
  .panel-toggle:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 0;
    color: var(--ink);
  }
  .tree-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.5rem;
    padding-left: 0.3rem;
  }
  .tree-header h2 {
    margin: 0;
    font-size: 0.9rem;
  }
  .tree-hint {
    display: flex;
    align-items: center;
    gap: 0.35rem;
    margin: 0 0 0.35rem;
    padding-left: 0.3rem;
    color: var(--muted);
    font-size: 0.7rem;
    line-height: 1.35;
  }
  .place-tree ul {
    margin: 0;
    padding: 0;
    list-style: none;
  }
  .tree-row {
    display: flex;
    align-items: center;
    gap: 0.1rem;
    min-width: 0;
    padding-left: calc(var(--depth, 0) * 0.85rem);
    border: 1px solid transparent;
    border-radius: 0.5rem;
  }
  .tree-row:hover {
    background: var(--raised);
  }
  .tree-row.active {
    background: var(--accent-wash);
  }
  .tree-row.active .tree-label {
    color: var(--accent-ink);
    font-weight: 700;
  }
  .tree-row.drop-target {
    border-color: var(--accent);
    background: var(--accent-wash);
    box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent) 25%, transparent);
  }
  .tree-row.dragging {
    opacity: 0.5;
  }
  .tree-toggle,
  .tree-toggle-spacer {
    display: grid;
    flex: 0 0 1.4rem;
    width: 1.4rem;
    height: 1.6rem;
    place-items: center;
  }
  .tree-toggle {
    padding: 0;
    border: 0;
    border-radius: 0.35rem;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
  }
  .tree-toggle :global(svg) {
    transition: transform 120ms ease;
  }
  .tree-toggle :global(svg.open) {
    transform: rotate(90deg);
  }
  .tree-label {
    display: flex;
    flex: 1;
    align-items: center;
    gap: 0.45rem;
    min-width: 0;
    overflow: hidden;
    min-height: 1.9rem;
    padding: 0 0.4rem 0 0.15rem;
    border: 0;
    background: transparent;
    color: var(--ink);
    cursor: pointer;
    font: inherit;
    font-size: 0.78rem;
    text-align: left;
  }
  .tree-label :global(svg) {
    flex-shrink: 0;
    color: var(--muted);
  }
  .tree-toggle:focus-visible,
  .tree-label:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
    border-radius: 0.4rem;
  }
  .tree-name {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .tree-code {
    flex-shrink: 0;
    margin-left: auto;
    color: var(--muted);
    font-size: 0.64rem;
    font-weight: 700;
  }
  .tree-loose {
    margin-top: 0.35rem;
    padding-top: 0.15rem;
    border-top-color: var(--line);
    border-radius: 0 0 0.5rem 0.5rem;
  }
  @media (prefers-reduced-motion: reduce) {
    .tree-toggle :global(svg) {
      transition: none;
    }
  }
</style>
