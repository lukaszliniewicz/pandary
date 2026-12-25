<script lang="ts">
  import ArchiveRestore from "@lucide/svelte/icons/archive-restore";
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import { t } from "$lib/i18n";

  interface RetiredItem {
    id: string;
    name: string;
    detail?: string;
  }

  interface Props {
    items: RetiredItem[];
    /** "Retired connections" */
    title: string;
    /** The item being restored, if any. */
    busyId?: string;
    disabled?: boolean;
    onrestore: (id: string) => void;
  }

  const {
    items,
    title,
    busyId = "",
    disabled = false,
    onrestore,
  }: Props = $props();
</script>

{#if items.length}
  <details class="retired">
    <summary
      ><ChevronDown size={15} />
      {title}
      <span>{items.length}</span></summary
    >
    <ul>
      {#each items as item (item.id)}
        <li>
          <span
            ><strong>{item.name}</strong>{#if item.detail}<small
                >{item.detail}</small
              >{/if}</span
          >
          <button
            class="button small"
            type="button"
            aria-label={t("Restore {name}", { name: item.name })}
            {disabled}
            onclick={() => onrestore(item.id)}
            >{#if busyId === item.id}<LoaderCircle
                class="spin"
                size={14}
              />{:else}<ArchiveRestore size={14} />{/if}
            {t("Restore")}</button
          >
        </li>
      {/each}
    </ul>
  </details>
{/if}

<style>
  .retired {
    border-top: 1px solid var(--line);
  }
  summary {
    display: flex;
    align-items: center;
    gap: 0.4rem;
    padding: 0.75rem 1.2rem;
    color: var(--muted);
    cursor: pointer;
    font-size: 0.78rem;
    font-weight: 650;
    list-style: none;
  }
  summary::-webkit-details-marker {
    display: none;
  }
  summary :global(svg) {
    transform: rotate(-90deg);
    transition: transform 120ms ease;
  }
  .retired[open] summary :global(svg) {
    transform: none;
  }
  summary span {
    font-weight: 500;
  }
  ul {
    margin: 0;
    padding: 0 0 0.4rem;
    list-style: none;
  }
  li {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
    padding: 0.5rem 1.2rem;
  }
  li > span {
    display: grid;
    min-width: 0;
    gap: 0.1rem;
  }
  strong {
    overflow-wrap: anywhere;
    font-size: 0.82rem;
  }
  small {
    color: var(--muted);
    font-size: 0.72rem;
  }
</style>
