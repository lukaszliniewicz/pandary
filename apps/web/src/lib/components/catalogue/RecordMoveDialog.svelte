<script lang="ts">
  import Dialog from "$lib/components/Dialog.svelte";
  import ScanDialog from "$lib/components/ScanDialog.svelte";
  import { tick } from "svelte";
  import CornerDownLeft from "@lucide/svelte/icons/corner-down-left";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import ScanLine from "@lucide/svelte/icons/scan-line";
  import Search from "@lucide/svelte/icons/search";
  import X from "@lucide/svelte/icons/x";
  import type { LocationNode } from "$lib/api/types";
  import { formatCode } from "$lib/recordCodes";
  import { findLabelled, type Scan } from "$lib/scan";
  import {
    canMoveAllInto,
    isContainerNode,
    placeName,
    placePath,
    subtreeIds,
    type MovableRecord,
  } from "$lib/recordMoves";
  import Rich from "$lib/components/Rich.svelte";
  import { locale, rich, t } from "$lib/i18n";

  interface Props {
    /** One record, or several moving together to the same place. */
    records: readonly MovableRecord[];
    nodes: readonly LocationNode[];
    loading?: boolean;
    /** Where focus goes on close; defaults to whatever had it on opening. */
    returnFocus?: HTMLElement | null;
    onclose: () => void;
    onmove: (destinationId: string | null) => Promise<boolean>;
  }

  const {
    records,
    nodes,
    loading = false,
    returnFocus = null,
    onclose,
    onmove,
  }: Props = $props();

  interface Destination {
    id: string | null;
    name: string;
    path: string;
    code: string | null;
    current: boolean;
  }

  let dialog = $state<HTMLDivElement>();
  let searchInput = $state<HTMLInputElement>();
  let query = $state("");
  // Nothing is highlighted until the person types or uses the arrows, so a
  // stray Enter never moves the record somewhere it was not sent.
  let active = $state(-1);
  let busy = $state(false);
  let scanning = $state(false);
  // Pointer position of the last hover, so a list scrolled by the arrow keys
  // under a still pointer keeps the keyboard's choice.
  let lastPointer = "";

  function normalise(value: string): string {
    return value
      .normalize("NFD")
      .replace(/\p{Diacritic}/gu, "")
      .toLocaleLowerCase();
  }

  const single = $derived(records.length === 1 ? records[0]! : null);
  const parents = $derived([
    ...new Set(records.map((entry) => entry.parentId)),
  ]);
  const heading = $derived(
    single
      ? t("Move “{title}”", { title: single.title })
      : t("Move {count, plural, one {# record} other {# records}}", {
          count: records.length,
        }),
  );
  const currentPlace = $derived(
    parents.length === 1
      ? t("Now in {nodes}", { nodes: placePath(nodes, parents[0] ?? null) })
      : t(
          "Now in {count, plural, one {# different place} other {# different places}}",
          { count: parents.length },
        ),
  );

  const destinations = $derived.by((): Destination[] => {
    const inside = new Set(
      records.flatMap((entry) => [...subtreeIds(nodes, entry.id)]),
    );
    // A destination is "current" only when every record is already there.
    const allIn = (id: string | null) =>
      records.every((entry) => entry.parentId === id);
    const listed = nodes
      .filter((node) => isContainerNode(node) && !inside.has(node.id))
      .map((node) => ({
        destination: {
          id: node.id,
          name: placeName(node),
          path: node.parent_id
            ? placePath(nodes, node.parent_id)
            : t("Top level"),
          code: node.code ?? null,
          current: allIn(node.id),
        } satisfies Destination,
        // Sorting by the full path lists places in tree order.
        order: placePath(nodes, node.id),
      }))
      .sort((left, right) => left.order.localeCompare(right.order, locale()))
      .map(({ destination }) => destination);
    return [
      {
        id: null,
        name: t("Loose / unassigned"),
        path: t("Not inside any place"),
        code: null,
        current: allIn(null),
      },
      ...listed,
    ];
  });

  const matches = $derived.by(() => {
    const words = normalise(query).split(/\s+/).filter(Boolean);
    if (!words.length) return destinations;
    return destinations.filter((destination) => {
      const haystack = normalise(
        `${destination.name} ${destination.path} ${destination.code ?? ""} ${
          destination.code ? formatCode(destination.code) : ""
        }`,
      );
      return words.every((word) => haystack.includes(word));
    });
  });

  const selected = $derived(matches[active] ?? null);

  $effect(() => {
    // Keep the highlighted row inside the filtered list.
    if (active >= matches.length) active = matches.length - 1;
  });

  function hover(event: MouseEvent, index: number): void {
    const point = `${event.clientX},${event.clientY}`;
    if (point === lastPointer) return;
    lastPointer = point;
    active = index;
  }

  async function choose(destination: Destination | null): Promise<void> {
    if (!destination || busy || destination.current) return;
    if (!canMoveAllInto(nodes, records, destination.id)) return;
    busy = true;
    try {
      if (await onmove(destination.id)) onclose();
    } finally {
      busy = false;
    }
  }

  async function highlight(index: number): Promise<void> {
    active = index;
    await tick();
    dialog
      ?.querySelector(`#move-option-${index}`)
      ?.scrollIntoView({ block: "nearest" });
  }

  /** Chooses the scanned place. Moving there still takes a press. */
  async function scanned(scan: Scan): Promise<string | (() => void)> {
    if (scan.kind !== "label")
      return t(
        "That is not a Pandary label. Scan the one on the box or shelf.",
      );
    if (loading)
      return t("The places are still loading. Try again in a moment.");
    const found = await findLabelled(scan.code);
    if ("problem" in found) return found.problem;
    const index = destinations.findIndex(({ id }) => id === found.nodeId);
    if (index < 0) {
      if (records.some(({ id }) => id === found.nodeId))
        return t("That label is on what you are moving.");
      return records.some(({ id }) => subtreeIds(nodes, id).has(found.nodeId))
        ? t("That place is inside what you are moving.")
        : t("That label is on something that cannot hold other things.");
    }
    const { current, name } = destinations[index]!;
    if (current) return t("Already in {name}.", { name });
    return () => {
      query = "";
      scanning = false;
      void highlight(index);
    };
  }

  function keydown(event: KeyboardEvent): void {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!matches.length) return;
      const step = event.key === "ArrowDown" ? 1 : -1;
      // From no highlight, Down starts at the top and Up at the bottom.
      const from = active < 0 ? (step > 0 ? -1 : matches.length) : active;
      void highlight((from + step + matches.length) % matches.length);
      return;
    }
    if (event.key === "Enter" && event.target === searchInput) {
      event.preventDefault();
      void choose(selected);
      return;
    }
  }
</script>

<Dialog
  labelledby="move-dialog-title"
  describedby="move-dialog-current"
  align="top"
  {busy}
  {returnFocus}
  onclose={() => onclose()}
  onkeydown={keydown}
>
  <div class="move-dialog card" bind:this={dialog}>
    <header class="move-header">
      <div>
        <h2 id="move-dialog-title">{heading}</h2>
        <p id="move-dialog-current">{currentPlace}</p>
      </div>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close")}
        disabled={busy}
        onclick={onclose}><X size={18} /></button
      >
    </header>

    <label class="move-search">
      <Search size={16} />
      <input
        bind:this={searchInput}
        bind:value={query}
        type="search"
        placeholder={t("Find a place, box or code")}
        autocomplete="off"
        spellcheck="false"
        role="combobox"
        aria-label={t("Find a destination")}
        aria-expanded="true"
        aria-controls="move-destinations"
        aria-activedescendant={active >= 0 && matches.length
          ? `move-option-${active}`
          : undefined}
        oninput={() => (active = query.trim() ? 0 : -1)}
      />
      <button
        class="move-scan"
        type="button"
        disabled={busy}
        onclick={() => (scanning = true)}
        ><ScanLine size={16} /> {t("Scan a label")}</button
      >
    </label>

    <ul
      class="move-options"
      id="move-destinations"
      role="listbox"
      aria-label={t("Destinations")}
    >
      {#if loading && destinations.length <= 1}
        <li class="move-empty" role="presentation">
          <LoaderCircle class="spin" size={16} />
          {t("Loading places…")}
        </li>
      {/if}
      {#each matches as destination, index (destination.id ?? "loose")}
        <li
          id={`move-option-${index}`}
          role="option"
          aria-selected={index === active}
          aria-disabled={destination.current}
          class:active={index === active}
          class:current={destination.current}
          onmousemove={(event) => hover(event, index)}
          tabindex="-1"
          onkeydown={(event) => {
            if (event.key !== "Enter") return;
            event.preventDefault();
            void choose(destination);
          }}
          onclick={() => {
            active = index;
            void choose(destination);
          }}
        >
          <span class="move-option-name">
            <strong>{destination.name}</strong>
            {#if destination.code}<span class="chip move-code"
                >{formatCode(destination.code)}</span
              >{/if}
            {#if destination.current}<span class="move-current"
                >{t("Current")}</span
              >{/if}
          </span>
          <span class="move-option-path">{destination.path}</span>
        </li>
      {/each}
      {#if !loading && !matches.length}
        <li class="move-empty" role="presentation">
          {t("Nothing matches “{query}”.", { query })}
        </li>
      {/if}
    </ul>

    <footer class="move-footer">
      <span class="move-hint"
        ><Rich parts={rich("↑ ↓ to choose · <icon></icon> to move")}
          >{#snippet icon()}<CornerDownLeft size={13} />{/snippet}</Rich
        ></span
      >
      <button
        class="button ghost"
        type="button"
        disabled={busy}
        onclick={onclose}>{t("Cancel")}</button
      >
      <button
        class="button primary"
        type="button"
        disabled={busy || !selected || selected.current}
        onclick={() => void choose(selected)}
        >{#if busy}<LoaderCircle class="spin" size={16} />{/if}
        {t("Move here")}</button
      >
    </footer>
  </div>
</Dialog>

{#if scanning}
  <ScanDialog
    title={t("Scan where it goes")}
    hint={t("Point the camera at the label on the box or shelf.")}
    returnFocus={searchInput ?? null}
    onclose={() => (scanning = false)}
    onscan={scanned}
  />
{/if}

<style>
  .move-dialog {
    display: grid;
    grid-template-rows: auto auto minmax(0, 1fr) auto;
    width: min(100%, 34rem);
    max-height: min(42rem, calc(100dvh - 2rem - min(14vh, 8rem)));
    padding: 0;
    overflow: hidden;
    box-shadow: var(--shadow-md);
  }
  .move-header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 1rem;
    padding: 1rem 1rem 0.6rem 1.15rem;
  }
  .move-header h2 {
    margin: 0;
    font-size: 1.05rem;
    overflow-wrap: anywhere;
  }
  .move-header p {
    margin: 0.25rem 0 0;
    color: var(--muted);
    font-size: 0.76rem;
    overflow-wrap: anywhere;
  }
  .move-search {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin: 0 1rem 0.6rem;
    padding: 0 0.75rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    background: var(--canvas);
    color: var(--muted);
  }
  .move-search:focus-within {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-wash);
  }
  .move-search input {
    flex: 1;
    min-width: 0;
    min-height: 2.6rem;
    border: 0;
    outline: none;
    background: transparent;
    color: var(--ink);
    font: inherit;
  }
  .move-scan {
    display: inline-flex;
    flex-shrink: 0;
    align-items: center;
    gap: 0.35rem;
    min-height: 2rem;
    margin-right: -0.35rem;
    padding: 0 0.55rem;
    border: 0;
    border-radius: 0.5rem;
    background: transparent;
    color: var(--accent);
    font: inherit;
    font-size: 0.76rem;
    font-weight: 700;
    cursor: pointer;
  }
  .move-scan:hover {
    background: var(--accent-wash);
  }
  .move-options {
    margin: 0;
    padding: 0.25rem 0.5rem 0.5rem;
    overflow-y: auto;
    border-top: 1px solid var(--line);
    list-style: none;
  }
  .move-options li[role="option"] {
    display: grid;
    gap: 0.1rem;
    padding: 0.5rem 0.65rem;
    border-radius: 0.55rem;
    cursor: pointer;
  }
  .move-options li.active {
    background: var(--accent-wash);
  }
  .move-options li.current {
    cursor: default;
    opacity: 0.6;
  }
  .move-option-name {
    display: flex;
    align-items: center;
    gap: 0.45rem;
    min-width: 0;
  }
  .move-option-name strong {
    min-width: 0;
    overflow: hidden;
    font-size: 0.84rem;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .move-code {
    flex-shrink: 0;
    min-height: 1.3rem;
    font-size: 0.64rem;
  }
  .move-current {
    flex-shrink: 0;
    color: var(--muted);
    font-size: 0.66rem;
    font-weight: 700;
  }
  .move-option-path {
    overflow: hidden;
    color: var(--muted);
    font-size: 0.7rem;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .move-empty {
    display: flex;
    align-items: center;
    gap: 0.45rem;
    padding: 0.85rem 0.65rem;
    color: var(--muted);
    font-size: 0.78rem;
  }
  .move-footer {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    padding: 0.7rem 1rem;
    border-top: 1px solid var(--line);
    background: var(--raised);
  }
  .move-hint {
    display: inline-flex;
    align-items: center;
    gap: 0.3rem;
    margin-right: auto;
    color: var(--muted);
    font-size: 0.7rem;
  }
  @media (max-width: 560px) {
    .move-hint {
      display: none;
    }
    .move-footer .button {
      flex: 1;
    }
  }
</style>
