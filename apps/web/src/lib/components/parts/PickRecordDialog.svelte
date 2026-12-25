<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import PackageOpen from "@lucide/svelte/icons/package-open";
  import Search from "@lucide/svelte/icons/search";
  import X from "@lucide/svelte/icons/x";
  import { onMount, type Snippet } from "svelte";
  import { SvelteMap, SvelteURLSearchParams } from "svelte/reactivity";
  import { api, mediaUrl } from "$lib/api/client";
  import type { CatalogueResponse } from "$lib/api/types";
  import Dialog from "$lib/components/Dialog.svelte";
  import { failureReason } from "$lib/components/LoadError.svelte";
  import { pickedRecord, type PickedRecord } from "$lib/parts";
  import { formatCode } from "$lib/recordCodes";
  import { t } from "$lib/i18n";

  interface Props {
    title: string;
    hint?: string;
    /** The button, given how many are chosen. */
    action: (count: number) => string;
    /** Choose several; otherwise a second choice replaces the first. */
    several?: boolean;
    /** Records that make no sense here, such as the thing itself. */
    exclude?: readonly string[];
    /** Whether the chosen ones become parts, so only one of a lot goes. */
    takesFromLots?: boolean;
    /** More to decide, between the list and the buttons. */
    more?: Snippet;
    onclose: () => void;
    /** Does it, and answers with what went wrong, if anything. */
    onpick: (records: PickedRecord[]) => Promise<string | null>;
  }

  const {
    title,
    hint = "",
    action,
    several = false,
    exclude = [],
    takesFromLots = false,
    more,
    onclose,
    onpick,
  }: Props = $props();

  const uid = $props.id();
  let query = $state("");
  let found = $state<PickedRecord[]>([]);
  let loading = $state(true);
  let problem = $state("");
  let busy = $state(false);
  const chosen = new SvelteMap<string, PickedRecord>();
  let latest = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const listed = $derived([
    ...[...chosen.values()].filter(({ id }) => !found.some((r) => r.id === id)),
    ...found,
  ]);

  async function search(): Promise<void> {
    const mine = ++latest;
    loading = true;
    const params = new SvelteURLSearchParams({
      limit: "30",
      scope: "items",
      search_mode: "lexical",
    });
    if (query.trim()) params.set("q", query.trim());
    try {
      const { results } = await api<CatalogueResponse>(`/catalogue?${params}`);
      if (mine !== latest) return;
      found = results
        .filter((result) => !exclude.includes(result.id))
        .map(pickedRecord);
      problem = "";
    } catch (error) {
      if (mine === latest) problem = failureReason(error);
    } finally {
      if (mine === latest) loading = false;
    }
  }

  function typed(): void {
    clearTimeout(timer);
    timer = setTimeout(() => void search(), 250);
  }

  function toggle(record: PickedRecord): void {
    if (chosen.has(record.id)) {
      chosen.delete(record.id);
      return;
    }
    if (!several) chosen.clear();
    chosen.set(record.id, record);
  }

  async function submit(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (busy || !chosen.size) return;
    busy = true;
    problem = "";
    try {
      problem = (await onpick([...chosen.values()])) ?? "";
    } finally {
      busy = false;
    }
  }

  onMount(() => {
    void search();
    return () => clearTimeout(timer);
  });
</script>

<Dialog
  labelledby={`${uid}-title`}
  describedby={hint ? `${uid}-hint` : undefined}
  align="top"
  {busy}
  onclose={() => onclose()}
>
  <form class="pick card" onsubmit={submit}>
    <header>
      <div>
        <h2 id={`${uid}-title`}>{title}</h2>
        {#if hint}<p class="muted" id={`${uid}-hint`}>{hint}</p>{/if}
      </div>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close")}
        disabled={busy}
        onclick={onclose}><X size={18} /></button
      >
    </header>
    <label class="search">
      <Search size={16} />
      <input
        type="search"
        placeholder={t("Name, code or description")}
        aria-label={t("Search your things")}
        autocomplete="off"
        data-autofocus
        bind:value={query}
        oninput={typed}
        onkeydown={(event) => {
          // Enter in the search looks again; it never sends a choice made before.
          if (event.key !== "Enter") return;
          event.preventDefault();
          clearTimeout(timer);
          void search();
        }}
      />
      {#if loading}<LoaderCircle class="spin" size={16} />{/if}
    </label>
    <ul aria-label={t("Your things")}>
      {#each listed as record (record.id)}
        {@const picked = chosen.has(record.id)}
        <li>
          <button
            type="button"
            aria-pressed={picked}
            disabled={busy}
            onclick={() => toggle(record)}
          >
            <span class="photo">
              {#if record.photoId}<img
                  src={mediaUrl(record.photoId, "thumbnail")}
                  alt=""
                  loading="lazy"
                />{:else}<PackageOpen size={20} />{/if}
            </span>
            <span class="what">
              <strong
                >{record.title}{#if record.code}<span class="chip"
                    >{formatCode(record.code)}</span
                  >{/if}</strong
              >
              <small>{record.place}</small>
              {#if takesFromLots && record.quantity > 1}<small
                  >{t("You have {quantity}. One is taken from them.", {
                    quantity: record.quantity,
                  })}</small
                >{/if}
            </span>
            <span class="tick"
              >{#if picked}<Check size={18} />{/if}</span
            >
          </button>
        </li>
      {:else}
        {#if !loading && !problem}<li class="muted none">
            {t("Nothing matches “{query}”.", { query })}
          </li>{/if}
      {/each}
    </ul>
    {#if more}<div class="more">{@render more()}</div>{/if}
    {#if problem}<p class="problem" role="alert">{problem}</p>{/if}
    <footer>
      <button
        class="button ghost"
        type="button"
        disabled={busy}
        onclick={onclose}>{t("Cancel")}</button
      >
      <button
        class="button primary"
        type="submit"
        disabled={busy || !chosen.size}
        >{#if busy}<LoaderCircle class="spin" size={16} />{/if}
        {action(chosen.size)}</button
      >
    </footer>
  </form>
</Dialog>

<style>
  .pick {
    display: grid;
    width: min(36rem, calc(100vw - 2rem));
    max-height: min(44rem, calc(100dvh - 2rem - min(14vh, 8rem)));
    grid-template-rows: auto auto minmax(6rem, 1fr);
    grid-auto-rows: auto;
    padding: 0;
    overflow: hidden;
  }
  header,
  footer {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 0.6rem;
    padding: 1rem 1.1rem 0.7rem;
  }
  footer {
    align-items: center;
    justify-content: flex-end;
    padding-block: 0.8rem;
    border-top: 1px solid var(--line);
  }
  h2 {
    margin: 0;
    overflow-wrap: anywhere;
    font-size: 1.1rem;
  }
  p {
    margin: 0.2rem 0 0;
  }
  .search {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin: 0 1.1rem 0.7rem;
    padding: 0 0.75rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    background: var(--canvas);
    color: var(--muted);
  }
  .search:focus-within {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-wash);
  }
  .search input {
    min-width: 0;
    min-height: 2.6rem;
    flex: 1;
    border: 0;
    outline: none;
    background: transparent;
    color: var(--ink);
    font: inherit;
  }
  ul {
    margin: 0;
    padding: 0;
    overflow-y: auto;
    border-top: 1px solid var(--line);
    list-style: none;
  }
  li + li {
    border-top: 1px solid var(--line);
  }
  li button {
    display: grid;
    width: 100%;
    grid-template-columns: 3rem minmax(0, 1fr) 1.4rem;
    align-items: center;
    gap: 0.75rem;
    padding: 0.55rem 1.1rem;
    border: 0;
    background: transparent;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
  }
  li button:hover {
    background: var(--raised);
  }
  li button[aria-pressed="true"] {
    background: var(--accent-wash);
  }
  .photo {
    display: grid;
    width: 3rem;
    height: 3rem;
    place-items: center;
    overflow: hidden;
    border-radius: 0.6rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .photo img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .what {
    display: grid;
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .what .chip {
    margin-left: 0.45rem;
  }
  .what small {
    color: var(--muted);
  }
  .tick {
    color: var(--accent);
  }
  .none {
    padding: 1rem 1.1rem;
  }
  .more {
    padding: 0.8rem 1.1rem;
    border-top: 1px solid var(--line);
  }
  .problem {
    margin: 0;
    padding: 0.6rem 1.1rem;
    color: var(--danger);
  }
</style>
