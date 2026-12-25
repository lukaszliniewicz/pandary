<script lang="ts">
  import ArrowDown from "@lucide/svelte/icons/arrow-down";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import Download from "@lucide/svelte/icons/download";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Printer from "@lucide/svelte/icons/printer";
  import X from "@lucide/svelte/icons/x";
  import { onDestroy, untrack } from "svelte";
  import { goto } from "$app/navigation";
  import { resolve } from "$app/paths";
  import { page } from "$app/state";
  import { api } from "$lib/api/client";
  import type { CatalogueValues, MoneyKey, ValueGroup } from "$lib/api/types";
  import LoadError, { failureReason } from "$lib/components/LoadError.svelte";
  import PageHeader from "$lib/components/PageHeader.svelte";
  import Amounts from "$lib/components/values/Amounts.svelte";
  import ValueRecords from "$lib/components/values/ValueRecords.svelte";
  import {
    changeScope,
    compareAmounts,
    groupingOf,
    groupings,
    scopeKeys,
    valueScope,
    valuesCsvUrl,
    valuesPath,
    type ValueGrouping,
  } from "$lib/values";
  import Rich from "$lib/components/Rich.svelte";
  import { rich, t } from "$lib/i18n";
  import { propertyName, categoryName } from "$lib/i18n/builtInNames";

  let values = $state<CatalogueValues | null>(null);
  /** What `values` answers, so that an earlier answer is never shown as this one. */
  let answered = $state("");
  let loading = $state(true);
  let problem = $state("");
  let order = $state<"name" | MoneyKey>("name");
  let request = 0;

  const by = $derived(groupingOf(page.url.searchParams));
  const scopeText = $derived(valueScope(page.url.searchParams).toString());
  const scope = $derived(new URLSearchParams(scopeText));
  const question = $derived(valuesPath("", scope, { group_by: by }));
  /** Only what belongs to no row of the table, for instance "No place". */
  const restOnly = $derived(page.url.searchParams.get("rest") === "1");
  const grouping = $derived(groupings.find(({ key }) => key === by)!);
  const restName = $derived(
    scope.has(scopeKeys[by]) ? grouping.inside : grouping.rest,
  );
  const shown = $derived(answered === question ? values : null);
  const total = $derived(
    restOnly
      ? shown?.groups.find((group) => group.kind === "rest")
      : shown?.total,
  );
  const rows = $derived.by(() => {
    if (!shown || restOnly) return [];
    const groups = [...shown.groups];
    // A single row that says "everything is here" explains nothing.
    if (groups.every((group) => group.kind === "rest")) return [];
    if (order === "name") return groups;
    const key = order;
    const currency = shown.total[key].amounts[0]?.currency;
    return groups.sort((left, right) =>
      compareAmounts(left[key], right[key], currency),
    );
  });
  const more = $derived({
    by: by as string,
    rest: restOnly ? "1" : "",
  });

  $effect(() => {
    void question;
    untrack(() => void load());
  });
  onDestroy(() => {
    request += 1;
  });

  async function load(): Promise<void> {
    const current = ++request;
    const asked = question;
    loading = true;
    problem = "";
    try {
      const answer = await api<CatalogueValues>(`/catalogue/values${asked}`);
      if (current !== request) return;
      values = answer;
      answered = asked;
    } catch (error) {
      if (current === request) problem = failureReason(error);
    } finally {
      if (current === request) loading = false;
    }
  }

  const here = (change: Parameters<typeof changeScope>[1]) =>
    valuesPath("/values", changeScope(scope, change), { by });

  const rowPath = (group: ValueGroup) =>
    group.kind === "rest"
      ? valuesPath("/values", scope, { by, rest: "1" })
      : valuesPath(
          "/values",
          changeScope(scope, { [scopeKeys[by]]: group.id }),
          // A collection has nothing below it, so it opens by place.
          { by: by === "collection" ? "place" : by },
        );

  function groupBy(next: ValueGrouping): void {
    void goto(resolve(valuesPath("/values", scope, { by: next })), {
      keepFocus: true,
      noScroll: true,
    });
  }
</script>

<svelte:head><title>{t("Values · Pandary")}</title></svelte:head>

<PageHeader
  title={t("Values")}
  description={t("What you paid for things and what they would fetch.")}
>
  {#if total?.records}
    <a class="button" href={resolve(valuesPath("/values/print", scope, more))}
      ><Printer size={16} /> {t("List to print")}</a
    >
    {#if !restOnly}
      <a class="button" href={valuesCsvUrl(scope)} rel="external" download
        ><Download size={16} /> {t("CSV")}</a
      >
    {/if}
  {/if}
</PageHeader>

{#if shown && (scopeText || restOnly)}
  <nav class="trail" aria-label={t("What these values cover")}>
    <a href={resolve(valuesPath("/values", new URLSearchParams(), { by }))}
      >{t("Everything")}</a
    >
    {#each shown.place as part, index (part.id)}
      <ChevronRight size={14} aria-hidden="true" />
      {#if index === shown.place.length - 1 && !restOnly}
        <strong aria-current="page">{part.name || t("Unnamed place")}</strong>
      {:else}
        <a href={resolve(here({ location_id: part.id }))}
          >{part.name || t("Unnamed place")}</a
        >
      {/if}
    {/each}
    {#each shown.category as part, index (part.id)}
      <ChevronRight size={14} aria-hidden="true" />
      {#if index === shown.category.length - 1 && !restOnly}
        <strong aria-current="page">{categoryName(part.name ?? "")}</strong>
      {:else}
        <a href={resolve(here({ category_id: part.id }))}
          >{categoryName(part.name ?? "")}</a
        >
      {/if}
    {/each}
    {#if shown.category.length && shown.place.length + (shown.collection ? 1 : 0)}
      <a
        class="drop"
        href={resolve(here({ category_id: null }))}
        aria-label={t("Leave out the category {name}", {
          name: categoryName(shown.category.at(-1)?.name ?? ""),
        })}><X size={14} /></a
      >
    {/if}
    {#if shown.collection}
      <ChevronRight size={14} aria-hidden="true" />
      <strong>{shown.collection.name}</strong>
      {#if shown.place.length + shown.category.length}
        <a
          class="drop"
          href={resolve(here({ collection_id: null }))}
          aria-label={t("Leave out the collection {name}", {
            name: shown.collection.name,
          })}><X size={14} /></a
        >
      {/if}
    {/if}
    {#if restOnly}
      <ChevronRight size={14} aria-hidden="true" />
      <strong aria-current="page">{restName}</strong>
    {/if}
  </nav>
{/if}

{#if problem}
  <LoadError
    message={t("Could not load the values.")}
    reason={problem}
    onretry={() => void load()}
    retrying={loading}
    stale={Boolean(shown)}
  />
{/if}

{#if shown}
  {#if !shown.columns.length}
    <section class="card none-yet">
      <h2>{t("There is no property for a value")}</h2>
      <p class="muted">
        {t(
          "“Purchase price” and “Resale value” are both switched off. An administrator can switch them on again in Settings, under Properties.",
        )}
      </p>
    </section>
  {:else}
    {#if total?.records}
      <section class="card ledger" aria-label={t("Totals")}>
        {#if !restOnly}
          <div class="ledger-tools">
            <div class="segmented" role="group" aria-label={t("Add up by")}>
              {#each groupings as option (option.key)}
                <button
                  type="button"
                  class:active={by === option.key}
                  aria-pressed={by === option.key}
                  onclick={() => groupBy(option.key)}>{option.label}</button
                >
              {/each}
            </div>
          </div>
        {/if}
        <table>
          <thead>
            <tr>
              <th
                scope="col"
                aria-sort={order === "name" ? "ascending" : "none"}
              >
                <button type="button" onclick={() => (order = "name")}
                  >{restOnly ? restName : grouping.label}
                  {#if order === "name" && rows.length > 1}<ArrowDown
                      size={13}
                      aria-hidden="true"
                    />{/if}</button
                >
              </th>
              {#each shown.columns as column (column.key)}
                <th
                  scope="col"
                  class="money"
                  aria-sort={order === column.key ? "descending" : "none"}
                >
                  <button type="button" onclick={() => (order = column.key)}
                    >{#if order === column.key && rows.length > 1}<ArrowDown
                        size={13}
                        aria-hidden="true"
                      />{/if}
                    {propertyName(column.name)}</button
                  >
                </th>
              {/each}
            </tr>
          </thead>
          <tbody class="sum">
            <tr>
              <th scope="row"
                >{t("Total")}<small
                  >{t("{records, plural, one {# record} other {# records}}", {
                    records: total.records,
                  })}</small
                ></th
              >
              {#each shown.columns as column (column.key)}
                <td class="money"><Amounts sum={total[column.key]} /></td>
              {/each}
            </tr>
          </tbody>
          <tbody>
            {#each rows as group (`${group.kind}${group.id}`)}
              <tr>
                <th scope="row">
                  {#if group.kind === "self"}
                    <a href={resolve("/catalogue/[id]", { id: group.id ?? "" })}
                      >{group.name
                        ? t("{name} itself", {
                            name:
                              by === "category"
                                ? categoryName(group.name)
                                : group.name,
                          })
                        : t("Unnamed place itself")}</a
                    >
                  {:else}
                    <a
                      class:rest={group.kind === "rest"}
                      href={resolve(rowPath(group))}
                      >{group.kind === "rest"
                        ? restName
                        : group.name
                          ? by === "category"
                            ? categoryName(group.name)
                            : group.name
                          : t("Unnamed place")}</a
                    >
                  {/if}
                  <small
                    >{t("{records, plural, one {# record} other {# records}}", {
                      records: group.records,
                    })}</small
                  >
                </th>
                {#each shown.columns as column (column.key)}
                  <td class="money"><Amounts sum={group[column.key]} /></td>
                {/each}
              </tr>
            {/each}
          </tbody>
        </table>
        {#if shown.overlapping && rows.length}
          <p class="note">
            {by === "place"
              ? t(
                  "Some records are in several places. They count in each row, and once in the total.",
                )
              : by === "category"
                ? t(
                    "Some records are in several categories. They count in each row, and once in the total.",
                  )
                : t(
                    "Some records are in several collections. They count in each row, and once in the total.",
                  )}
          </p>
        {/if}
      </section>
    {:else}
      <section class="card none-yet">
        <h2>
          {scopeText || restOnly
            ? t("Nothing here has a value")
            : t("No values yet")}
        </h2>
        <p class="muted">
          {#if shown.missing}
            {t(
              "Type what you paid beside a few things below, and the totals appear here.",
            )}
          {:else}
            {t(
              "Give an item or a book a purchase price or a resale value, and it is added up here.",
            )}
          {/if}
        </p>
      </section>
    {/if}
    {#if shown.suggested && !restOnly}
      <p class="suggested">
        {#if shown.suggested === 1}
          <Rich
            parts={rich(
              "1 record has a suggested value that does not count yet. Confirm it in <link>Review</link>.",
            )}
            >{#snippet link(text)}<a href={resolve("/review")}>{text}</a
              >{/snippet}</Rich
          >
        {:else}
          <Rich
            parts={rich(
              "{suggested, number} records have suggested values that do not count yet. Confirm them in <link>Review</link>.",
              { suggested: shown.suggested },
            )}
            >{#snippet link(text)}<a href={resolve("/review")}>{text}</a
              >{/snippet}</Rich
          >
        {/if}
      </p>
    {/if}
    {#key `${question} ${restOnly}`}
      <ValueRecords
        {scope}
        columns={shown.columns}
        valued={total?.records ?? 0}
        missing={restOnly ? 0 : shown.missing}
        restOf={restOnly ? by : null}
        currency={shown.total.purchase_price.amounts[0]?.currency ??
          shown.total.resale_value.amounts[0]?.currency}
        onvalued={() => void load()}
      />
    {/key}
  {/if}
{:else if loading}
  <p class="loading" role="status">
    <LoaderCircle class="spin" size={20} />
    {t("Adding up…")}
  </p>
{/if}

<style>
  .trail {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.3rem;
    margin: -0.4rem 0 1rem;
    color: var(--muted);
    font-size: 0.875rem;
  }
  .trail strong {
    color: var(--ink);
    font-weight: 650;
  }
  .trail a:hover {
    color: var(--ink);
    text-decoration: underline;
  }
  .drop {
    display: inline-grid;
    width: 1.5rem;
    height: 1.5rem;
    place-items: center;
    border-radius: 0.4rem;
  }
  .drop:hover {
    background: var(--accent-wash);
  }
  .ledger-tools {
    padding: 0.85rem 1.1rem 0.35rem;
  }
  table {
    width: 100%;
    border-collapse: collapse;
  }
  th,
  td {
    padding: 0.65rem 0.6rem;
    text-align: left;
    vertical-align: top;
    font-weight: 400;
  }
  th:first-child {
    padding-left: 1.1rem;
    overflow-wrap: anywhere;
  }
  td:last-child,
  th:last-child {
    padding-right: 1.1rem;
  }
  .money {
    width: 11.6rem;
    text-align: right;
  }
  thead button {
    display: inline-flex;
    align-items: center;
    gap: 0.25rem;
    padding: 0;
    border: 0;
    background: none;
    color: var(--muted);
    cursor: pointer;
    font-size: 0.8125rem;
    font-weight: 600;
  }
  thead button:hover {
    color: var(--ink);
  }
  tbody tr {
    border-top: 1px solid var(--line);
  }
  tbody th small {
    display: block;
    color: var(--muted);
    font-size: 0.75rem;
    font-weight: 400;
    letter-spacing: 0;
  }
  tbody th a {
    font-weight: 600;
  }
  tbody th a:hover {
    text-decoration: underline;
  }
  tbody th a.rest {
    color: var(--muted);
    font-weight: 500;
  }
  .sum th,
  .sum td {
    padding-block: 0.8rem 0.9rem;
    font-size: 1.35rem;
    font-weight: 700;
    letter-spacing: -0.02em;
    line-height: 1.3;
  }
  .note {
    margin: 0;
    padding: 0.7rem 1.1rem 0.85rem;
    border-top: 1px solid var(--line);
    color: var(--muted);
    font-size: 0.8125rem;
  }
  .suggested {
    margin: 0.85rem 0 0;
    color: var(--muted);
    font-size: 0.875rem;
  }
  .suggested :global(a) {
    color: var(--accent-ink);
    font-weight: 600;
    text-decoration: underline;
  }
  .none-yet {
    padding: 1.4rem;
  }
  .none-yet h2 {
    margin: 0 0 0.35rem;
    font-size: 1.05rem;
  }
  .none-yet p {
    max-width: 36rem;
    margin: 0;
  }
  .loading {
    display: flex;
    align-items: center;
    gap: 0.6rem;
    color: var(--muted);
  }
  @media (max-width: 560px) {
    .money {
      width: 1%;
    }
    th,
    td {
      padding-inline: 0.35rem;
      font-size: 0.875rem;
    }
    .sum th,
    .sum td {
      font-size: 1rem;
    }
  }
</style>
