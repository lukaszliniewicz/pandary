<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Undo2 from "@lucide/svelte/icons/undo-2";
  import { onDestroy, onMount } from "svelte";
  import { api } from "$lib/api/client";
  import type { LoanItem, LoanList } from "$lib/api/types";
  import RecordRows from "$lib/components/catalogue/RecordRows.svelte";
  import LoadError, { failureReason } from "$lib/components/LoadError.svelte";
  import PageHeader from "$lib/components/PageHeader.svelte";
  import { dueWhen, localToday, longDate } from "$lib/dueDates";
  import { byBorrower, returnLoans } from "$lib/loans";
  import { recordTitle } from "$lib/recordTitle";
  import { t } from "$lib/i18n";

  const LIMIT = 500;

  let today = $state(localToday());
  let list = $state<LoanList | null>(null);
  let loading = $state(true);
  let problem = $state("");
  let returning = $state<LoanItem[]>([]);
  let request = 0;

  const people = $derived(byBorrower(list?.items ?? []));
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
      const answer = await api<LoanList>(`/catalogue/loans?limit=${LIMIT}`);
      if (current !== request) return;
      today = localToday();
      list = answer;
    } catch (error) {
      if (current === request) problem = failureReason(error);
    } finally {
      if (current === request) loading = false;
    }
  }

  async function returned(items: LoanItem[]): Promise<void> {
    if (returning.length) return;
    returning = items;
    await returnLoans(
      items.map((item) => ({
        id: item.node_id,
        title: recordTitle(item.title, item.kind.display_name),
        version: item.node_revision,
        lentTo: item.lent_to,
        lentOn: item.lent_on,
        dueBack: item.due_back,
      })),
      () => void load(),
    );
    returning = [];
  }
</script>

<svelte:head><title>{t("Lent out · Pandary")}</title></svelte:head>

<PageHeader
  title={t("Lent out")}
  description={t("Who has what, and since when.")}
/>

{#if problem}
  <LoadError
    message={t("Could not load what is lent out.")}
    reason={problem}
    onretry={() => void load()}
    retrying={loading}
    stale={Boolean(list)}
  />
{/if}

{#if list}
  {#each people as person (person.name.toLowerCase())}
    <RecordRows
      title={person.name}
      items={person.items}
      key={(item) => item.node_id}
      detail={(item) =>
        item.place
          ? t("Belongs in {place}", { place: item.place })
          : t("No place")}
    >
      {#snippet groupAction()}
        {#if person.items.length > 1}
          <button
            class="button ghost small"
            type="button"
            disabled={returning.length > 0}
            onclick={() => void returned(person.items)}
            >{t("All {count, number} are back", {
              count: person.items.length,
            })}</button
          >
        {/if}
      {/snippet}
      {#snippet facts(item)}
        <strong
          >{item.lent_on
            ? t("Since {date}", { date: longDate(item.lent_on) })
            : t("Since when is not known")}</strong
        >
        {#if item.due_back}
          <small class:late={item.due_back < today}
            >{t("Due back {date} ({when})", {
              date: longDate(item.due_back),
              when: dueWhen(item.due_back, today),
            })}</small
          >
        {/if}
      {/snippet}
      {#snippet action(item)}
        <button
          class="button small"
          type="button"
          disabled={returning.length > 0}
          aria-label={t("{title}: returned", {
            title: recordTitle(item.title, item.kind.display_name),
          })}
          onclick={() => void returned([item])}
        >
          {#if returning.includes(item)}
            <LoaderCircle class="spin" size={15} />
          {:else}<Undo2 size={15} />{/if}
          {t("Returned")}
        </button>
      {/snippet}
    </RecordRows>
  {:else}
    <section class="card empty">
      <h2>{t("Everything is at home")}</h2>
      <p class="muted">
        {t(
          "Open a record and press “Lend” when someone borrows it. It stays here until you say it is back.",
        )}
      </p>
    </section>
  {/each}
  {#if hidden > 0}
    <p class="muted">
      {t("{hidden, number} more. Mark some as returned to see them.", {
        hidden,
      })}
    </p>
  {/if}
{:else if loading}
  <p class="loading" role="status">
    <LoaderCircle class="spin" size={20} />
    {t("Looking up who has what…")}
  </p>
{/if}

<style>
  .empty {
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
