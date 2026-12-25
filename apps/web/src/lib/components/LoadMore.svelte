<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import { t } from "$lib/i18n";

  const {
    shown,
    total = null,
    hasMore,
    loading = false,
    onmore,
  }: {
    shown: number;
    total?: number | null;
    hasMore: boolean;
    loading?: boolean;
    onmore: () => void;
  } = $props();
</script>

{#if hasMore || (total !== null && total > shown)}
  <div class="load-more">
    <span
      >{total !== null
        ? t("Showing {shown, number} of {total, number}", { shown, total })
        : t("Showing {shown, number}", { shown })}</span
    >
    {#if hasMore}<button
        class="button small"
        type="button"
        disabled={loading}
        onclick={onmore}
        >{#if loading}<LoaderCircle size={15} class="spin" />{/if}
        {t("Show more")}</button
      >{/if}
  </div>
{/if}

<style>
  .load-more {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 0;
    color: var(--muted);
    font-size: 0.875rem;
  }
</style>
