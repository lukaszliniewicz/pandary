<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Minus from "@lucide/svelte/icons/minus";
  import Pencil from "@lucide/svelte/icons/pencil";
  import { onDestroy, onMount } from "svelte";
  import { api } from "$lib/api/client";
  import type { StockItem, StockList } from "$lib/api/types";
  import AddStockDialog from "$lib/components/catalogue/AddStockDialog.svelte";
  import RecordRows from "$lib/components/catalogue/RecordRows.svelte";
  import LoadError, { failureReason } from "$lib/components/LoadError.svelte";
  import PageHeader from "$lib/components/PageHeader.svelte";
  import { recordTitle } from "$lib/recordTitle";
  import { changeCount, stockText, type StockedRecord } from "$lib/stock";
  import { t } from "$lib/i18n";

  const LIMIT = 500;

  let list = $state<StockList | null>(null);
  let loading = $state(true);
  let problem = $state("");
  let working = $state<StockItem | null>(null);
  let adding = $state<StockItem | null>(null);
  let request = 0;

  const toBuy = $derived(list?.items.filter((item) => item.buy > 0) ?? []);
  const enough = $derived(list?.items.filter((item) => item.buy <= 0) ?? []);
  const hidden = $derived(list ? list.total - list.items.length : 0);

  onMount(() => void load());
  onDestroy(() => {
    request += 1;
  });

  async function load(): Promise<void> {
    const current = ++request;
    loading = true;
    problem = "";
    try {
      const answer = await api<StockList>(`/catalogue/stock?limit=${LIMIT}`);
      if (current === request) list = answer;
    } catch (error) {
      if (current === request) problem = failureReason(error);
    } finally {
      if (current === request) loading = false;
    }
  }

  const titleOf = (item: StockItem): string =>
    recordTitle(item.title, item.kind.display_name);

  const stocked = (item: StockItem): StockedRecord => ({
    id: item.node_id,
    title: titleOf(item),
    version: item.node_revision,
    toBuy: item.to_buy,
  });

  async function count(item: StockItem, by: number): Promise<void> {
    if (working) return;
    working = item;
    await changeCount(stocked(item), by, load);
    working = null;
  }
</script>

<svelte:head><title>{t("Shopping list · Pandary")}</title></svelte:head>

<PageHeader
  title={t("Shopping list")}
  description={t("What is running low, and what you want more of.")}
/>

{#if problem}
  <LoadError
    message={t("Could not load the shopping list.")}
    reason={problem}
    onretry={() => void load()}
    retrying={loading}
    stale={Boolean(list)}
  />
{/if}

{#if list}
  {#if toBuy.length}
    <RecordRows
      title={t("To buy")}
      items={toBuy}
      key={(item) => item.node_id}
      detail={(item) => item.place ?? t("No place")}
    >
      {#snippet facts(item)}
        <strong>{t("Buy {buy, number}", { buy: item.buy })}</strong>
        <small class:late={item.quantity === 0}>{stockText(item)}</small>
      {/snippet}
      {#snippet action(item)}
        <span class="bought">
          <button
            class="button small"
            type="button"
            disabled={working !== null}
            aria-label={t("{title}: bought {buy, number}", {
              title: titleOf(item),
              buy: item.buy,
            })}
            onclick={() => void count(item, Math.ceil(item.buy))}
          >
            {#if working === item}<LoaderCircle class="spin" size={15} />
            {:else}<Check size={15} />{/if}
            {t("Bought {buy, number}", { buy: item.buy })}
          </button>
          <button
            class="icon-button"
            type="button"
            disabled={working !== null}
            aria-label={t("{title}: bought another number", {
              title: titleOf(item),
            })}
            title={t("Bought another number")}
            onclick={() => (adding = item)}><Pencil size={15} /></button
          >
        </span>
      {/snippet}
    </RecordRows>
  {:else}
    <section class="card empty">
      <h2>{list.total ? t("Nothing to buy") : t("Your list is empty")}</h2>
      <p class="muted">
        {#if list.total}{t("You have enough of everything you keep in stock.")}
        {:else}{t(
            "Open a thing you use up, press “Stock” and say how many you want to keep. It turns up here when there are fewer.",
          )}{/if}
      </p>
    </section>
  {/if}
  {#if enough.length}
    <RecordRows
      title={t("Enough at home")}
      items={enough}
      key={(item) => item.node_id}
      detail={(item) => item.place ?? t("No place")}
    >
      {#snippet facts(item)}
        <strong
          >{t("{quantity, number} left", { quantity: item.quantity })}</strong
        >
        <small
          >{t("Keep at least {minimum, number}", {
            minimum: item.minimum,
          })}</small
        >
      {/snippet}
      {#snippet action(item)}
        <button
          class="button small"
          type="button"
          disabled={working !== null}
          aria-label={t("{title}: used one", { title: titleOf(item) })}
          onclick={() => void count(item, -1)}
        >
          {#if working === item}<LoaderCircle class="spin" size={15} />
          {:else}<Minus size={15} />{/if}
          {t("Used one")}
        </button>
      {/snippet}
    </RecordRows>
  {/if}
  {#if hidden > 0}
    <p class="muted">
      {t(
        "{hidden, plural, one {# more is not shown.} other {# more are not shown.}}",
        {
          hidden,
        },
      )}
    </p>
  {/if}
{:else if loading}
  <p class="loading" role="status">
    <LoaderCircle class="spin" size={20} />
    {t("Looking up what is running low…")}
  </p>
{/if}

{#if adding}
  <AddStockDialog
    record={stocked(adding)}
    suggested={adding.buy}
    onclose={() => (adding = null)}
    onchange={load}
  />
{/if}

<style>
  .bought {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.25rem;
  }
  .bought .icon-button {
    width: 2.2rem;
    height: 2.2rem;
  }
  .empty {
    margin-bottom: 1rem;
    padding: 1.4rem;
  }
  .empty h2 {
    margin: 0 0 0.35rem;
    font-size: 1.05rem;
  }
  .empty p {
    max-width: 36rem;
    margin: 0;
  }
  .loading {
    display: flex;
    align-items: center;
    gap: 0.6rem;
    color: var(--muted);
  }
</style>
