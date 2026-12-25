<script lang="ts" module>
  /** What a row needs to name and picture a record. */
  export interface ListedRecord {
    node_id: string;
    title: string | null;
    kind: { key: string; display_name: string };
    representative_media_id: string | null;
  }
</script>

<script lang="ts" generics="Item extends ListedRecord">
  import BookOpen from "@lucide/svelte/icons/book-open";
  import PackageOpen from "@lucide/svelte/icons/package-open";
  import type { Snippet } from "svelte";
  import { resolve } from "$app/paths";
  import { mediaUrl } from "$lib/api/client";
  import { recordTitle } from "$lib/recordTitle";
  import { kindName } from "$lib/i18n/builtInNames";

  interface Props {
    title: string;
    items: readonly Item[];
    key: (item: Item) => string;
    /** The small line under the name. */
    detail: (item: Item) => string;
    /** The dates or numbers, beside the name. */
    facts: Snippet<[Item]>;
    /** What can be done with it, after the facts. */
    action: Snippet<[Item]>;
    /** Beside the title, for the whole group. */
    groupAction?: Snippet;
  }

  const { title, items, key, detail, facts, action, groupAction }: Props =
    $props();
</script>

<section class="card record-rows" aria-label={title}>
  <header>
    <h2>{title}</h2>
    {@render groupAction?.()}
  </header>
  <ul>
    {#each items as item (key(item))}
      <li>
        <a href={resolve("/catalogue/[id]", { id: item.node_id })}>
          <span class="photo">
            {#if item.representative_media_id}
              <img
                src={mediaUrl(item.representative_media_id, "thumbnail")}
                alt=""
              />
            {:else if item.kind.key === "book"}<BookOpen size={20} />
            {:else}<PackageOpen size={20} />{/if}
          </span>
          <span class="what">
            <strong
              >{recordTitle(
                item.title,
                kindName(item.kind.display_name),
              )}</strong
            >
            <small>{detail(item)}</small>
          </span>
          <span class="facts">{@render facts(item)}</span>
        </a>
        {@render action(item)}
      </li>
    {/each}
  </ul>
</section>

<style>
  .record-rows {
    margin-bottom: 1rem;
    padding: 1rem 0 0;
  }
  header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 0.4rem 1rem;
    padding: 0 1.1rem 0.75rem;
  }
  h2 {
    margin: 0;
    overflow-wrap: anywhere;
    font-size: 1rem;
  }
  ul {
    margin: 0;
    padding: 0;
    list-style: none;
  }
  li {
    display: grid;
    /* The last column is kept free, so the facts line up without a button. */
    grid-template-columns: minmax(0, 1fr) 9.2rem;
    align-items: center;
    gap: 0.75rem;
    padding-right: 1.1rem;
    border-top: 1px solid var(--line);
  }
  a {
    display: grid;
    min-width: 0;
    grid-template-columns: 3.2rem minmax(0, 1fr) minmax(0, 15rem);
    align-items: center;
    gap: 0.75rem;
    padding: 0.7rem 0 0.7rem 1.1rem;
  }
  a:hover .what strong {
    text-decoration: underline;
  }
  .photo {
    display: grid;
    width: 3.2rem;
    height: 3.2rem;
    place-items: center;
    overflow: hidden;
    border-radius: 0.65rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .photo img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .what,
  .facts {
    display: grid;
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .facts :global(strong) {
    font-weight: 600;
  }
  small,
  .facts :global(small) {
    color: var(--muted);
  }
  .facts :global(small.late) {
    color: var(--danger);
    font-weight: 600;
  }
  @media (max-width: 720px) {
    li {
      grid-template-columns: minmax(0, 1fr);
      padding: 0.7rem 1.1rem;
    }
    a {
      grid-template-columns: 3.2rem minmax(0, 1fr);
      padding: 0;
    }
    .facts {
      grid-column: 2;
    }
    li :global(.button) {
      margin-left: 3.95rem;
      justify-self: start;
    }
  }
</style>
