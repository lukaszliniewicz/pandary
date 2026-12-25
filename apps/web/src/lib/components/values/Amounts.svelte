<!-- The sums of one row in one column, one line per currency. -->
<script lang="ts">
  import type { ValueSum } from "$lib/api/types";
  import { formatAmount } from "$lib/values";
  import { t } from "$lib/i18n";

  const { sum }: { sum: ValueSum } = $props();
</script>

{#each sum.amounts as entry (entry.currency)}
  <span class="amount">{formatAmount(entry.amount)} {entry.currency}</span>
{:else}
  <span class="amount none"
    ><span aria-hidden="true">–</span><span class="visually-hidden"
      >{t("None")}</span
    ></span
  >
{/each}
{#if sum.estimates}
  <small
    >{sum.estimates === sum.records
      ? sum.records === 1
        ? t("an estimate")
        : t("all estimates")
      : sum.estimates === 1
        ? t("1 estimate")
        : t("{estimates, number} estimates", {
            estimates: sum.estimates,
          })}</small
  >
{/if}

<style>
  .amount {
    display: block;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }
  .none {
    color: var(--faint);
  }
  small {
    color: var(--muted);
    font-size: 0.75rem;
    font-weight: 400;
    letter-spacing: 0;
  }
</style>
