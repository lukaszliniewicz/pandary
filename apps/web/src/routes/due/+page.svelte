<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import HandHelping from "@lucide/svelte/icons/hand-helping";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Undo2 from "@lucide/svelte/icons/undo-2";
  import { onDestroy, onMount } from "svelte";
  import { resolve } from "$app/paths";
  import { runCatalogueCommands } from "$lib/api/catalogueCommands";
  import { api } from "$lib/api/client";
  import type { DueItem, DueList } from "$lib/api/types";
  import RecordRows from "$lib/components/catalogue/RecordRows.svelte";
  import LoadError, { failureReason } from "$lib/components/LoadError.svelte";
  import PageHeader from "$lib/components/PageHeader.svelte";
  import {
    dueReasonLabels,
    dueWhen,
    localToday,
    longDate,
  } from "$lib/dueDates";
  import { returnLoans } from "$lib/loans";
  import { recordTitle } from "$lib/recordTitle";
  import { notify } from "$lib/stores/toasts";
  import { t, tc } from "$lib/i18n";

  const SOON_DAYS = 60;
  const YEAR_DAYS = 366;

  let today = $state(localToday());
  let list = $state<DueList | null>(null);
  let days = $state(SOON_DAYS);
  let loading = $state(true);
  let problem = $state("");
  let working = $state<DueItem | null>(null);
  let request = 0;

  const groups = $derived(
    [
      {
        title: t("Overdue"),
        items: list?.items.filter((item) => item.due_on < today) ?? [],
      },
      {
        title: t("Coming up"),
        items: list?.items.filter((item) => item.due_on >= today) ?? [],
      },
    ].filter((group) => group.items.length),
  );
  const hidden = $derived(list ? list.total - list.items.length : 0);

  onMount(() => void load());
  onDestroy(() => {
    request += 1;
  });

  async function load(within = days): Promise<void> {
    const current = ++request;
    loading = true;
    problem = "";
    const asked = localToday();
    try {
      const answer = await api<DueList>(
        `/catalogue/due?today=${asked}&within_days=${within}&limit=200`,
      );
      if (current !== request) return;
      today = asked;
      days = within;
      list = answer;
    } catch (error) {
      if (current === request) problem = failureReason(error);
    } finally {
      if (current === request) loading = false;
    }
  }

  async function serviced(item: DueItem): Promise<void> {
    if (working) return;
    working = item;
    try {
      await runCatalogueCommands([
        {
          op: "set_property",
          node: item.node_id,
          key: "last_serviced",
          value: localToday(),
        },
      ]);
      notify(
        item.title
          ? t("{title} was serviced today.", { title: item.title })
          : t("The record was serviced today."),
        "positive",
      );
      await load();
    } catch (error) {
      notify(failureReason(error), "danger");
    } finally {
      working = null;
    }
  }

  async function returned(item: DueItem): Promise<void> {
    if (working) return;
    working = item;
    await returnLoans(
      [
        {
          id: item.node_id,
          title: recordTitle(item.title, item.kind.display_name),
          version: item.node_revision,
          lentTo: item.lent_to,
          lentOn: item.lent_on,
          dueBack: item.due_on,
        },
      ],
      () => void load(),
    );
    working = null;
  }
</script>

<svelte:head><title>{t("Coming up · Pandary")}</title></svelte:head>

<PageHeader
  title={tc("page", "Coming up")}
  description={t(
    "Warranties that end, things that expire, services that are due and loans to come back.",
  )}
>
  <a class="button" href={resolve("/loans")}
    ><HandHelping size={17} /> {t("Lent out")}</a
  >
</PageHeader>

{#if problem}
  <LoadError
    message={t("Could not load what is due.")}
    reason={problem}
    onretry={() => void load()}
    retrying={loading}
    stale={Boolean(list)}
  />
{/if}

{#if list}
  {#each groups as group (group.title)}
    <RecordRows
      title={group.title}
      items={group.items}
      key={(item) => item.node_id + item.reason}
      detail={(item) =>
        [
          item.lent_to && t("Lent to {lentTo}", { lentTo: item.lent_to }),
          item.place ?? (item.lent_to ? "" : t("Loose / unassigned")),
        ]
          .filter(Boolean)
          .join(" · ")}
    >
      {#snippet facts(item)}
        <strong
          >{item.reason === "expiry" && item.due_on < today
            ? t("Expired")
            : dueReasonLabels[item.reason]}
          {longDate(item.due_on)}</strong
        >
        <small class:late={item.due_on < today}
          >{dueWhen(item.due_on, today)}</small
        >
      {/snippet}
      {#snippet action(item)}
        {#if item.reason === "service" || item.reason === "loan"}
          {@const service = item.reason === "service"}
          {@const title = recordTitle(item.title, item.kind.display_name)}
          {@const done = service ? t("Serviced today") : t("Returned")}
          <button
            class="button small"
            type="button"
            disabled={Boolean(working)}
            aria-label={service
              ? t("{title}: serviced today", { title })
              : t("{title}: returned", { title })}
            onclick={() => void (service ? serviced : returned)(item)}
          >
            {#if working === item}<LoaderCircle class="spin" size={15} />
            {:else if service}<Check size={15} />
            {:else}<Undo2 size={15} />{/if}
            {done}
          </button>
        {/if}
      {/snippet}
    </RecordRows>
  {:else}
    <section class="card due-empty">
      <h2>
        {days > SOON_DAYS
          ? t("Nothing due in the next year")
          : t("Nothing due in the next two months")}
      </h2>
      <p class="muted">
        {t(
          "Give a record a “Warranty until”, “Expires or best before” or “Service every” property, or lend it until a date, and it shows up here in time.",
        )}
      </p>
    </section>
  {/each}
  {#if hidden > 0}
    <p class="muted due-hidden">
      {t("{hidden, number} more later. Deal with the first ones to see them.", {
        hidden,
      })}
    </p>
  {/if}
  {#if days <= SOON_DAYS}
    <button
      class="button ghost"
      type="button"
      disabled={loading}
      onclick={() => void load(YEAR_DAYS)}>{t("Look a year ahead")}</button
    >
  {/if}
{:else if loading}
  <p class="due-loading" role="status">
    <LoaderCircle class="spin" size={20} />
    {t("Looking through the dates…")}
  </p>
{/if}

<style>
  .due-empty {
    margin-bottom: 1rem;
    padding: 1.4rem;
  }
  .due-empty h2 {
    margin: 0 0 0.35rem;
    font-size: 1.05rem;
  }
  .due-empty p {
    max-width: 36rem;
    margin: 0;
  }
  .due-loading {
    display: flex;
    align-items: center;
    gap: 0.6rem;
    color: var(--muted);
  }
</style>
