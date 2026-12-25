<!-- The list for an insurer: an ordinary page that the browser prints or saves. -->
<script lang="ts">
  import ArrowLeft from "@lucide/svelte/icons/arrow-left";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Printer from "@lucide/svelte/icons/printer";
  import { onDestroy, onMount } from "svelte";
  import { resolve } from "$app/paths";
  import { page } from "$app/state";
  import { api, mediaUrl } from "$lib/api/client";
  import { appendPage } from "$lib/api/paging";
  import type {
    CatalogueValues,
    ValuedRecord,
    ValuedRecordPage,
  } from "$lib/api/types";
  import LoadError, { failureReason } from "$lib/components/LoadError.svelte";
  import Amounts from "$lib/components/values/Amounts.svelte";
  import { localToday, longDate } from "$lib/dueDates";
  import { formatCode } from "$lib/recordCodes";
  import { authState } from "$lib/stores/auth";
  import {
    byPlace,
    formatAmount,
    groupingOf,
    groupings,
    recordName,
    scopeKeys,
    sumOf,
    valueScope,
    valuesPath,
  } from "$lib/values";
  import { t } from "$lib/i18n";
  import { categoryName, propertyName } from "$lib/i18n/builtInNames";

  const PAGE = 500;
  /** Above this many, photos make the browser work hard, so they start switched off. */
  const MANY = 300;

  let values = $state<CatalogueValues | null>(null);
  let items = $state<ValuedRecord[]>([]);
  let complete = $state(false);
  let problem = $state("");
  let photos = $state(true);
  const settled = $state<Record<string, true>>({});
  let request = 0;

  const params = page.url.searchParams;
  const scope = valueScope(params);
  const by = groupingOf(params);
  const restOnly = params.get("rest") === "1";
  const restName = (() => {
    const grouping = groupings.find(({ key }) => key === by)!;
    return scope.has(scopeKeys[by]) ? grouping.inside : grouping.rest;
  })();
  const back = valuesPath("/values", scope, { by, rest: restOnly ? "1" : "" });

  const covers = $derived(
    values
      ? [
          values.place
            .map((part) => part.name || t("Unnamed place"))
            .join(" › "),
          values.category
            .map((part) => categoryName(part.name ?? ""))
            .join(" › "),
          values.collection?.name ?? "",
          restOnly ? restName : "",
        ].filter(Boolean)
      : [],
  );
  const places = $derived(byPlace(items));
  const pictured = $derived(
    items.filter((item) => item.representative_media_id),
  );
  const waiting = $derived(
    photos ? pictured.filter((item) => !settled[item.node_id]).length : 0,
  );
  const width = $derived((values?.columns.length ?? 0) + 2);

  onMount(() => void load());
  onDestroy(() => {
    request += 1;
  });

  async function load(): Promise<void> {
    const current = ++request;
    problem = "";
    complete = false;
    try {
      const totals = await api<CatalogueValues>(
        `/catalogue/values${valuesPath("", scope, { group_by: by })}`,
      );
      if (current !== request) return;
      const found = await everyRecord(current);
      if (!found) return;
      photos = found.length <= MANY;
      items = found;
      values = totals;
      complete = true;
    } catch (error) {
      if (current === request) problem = failureReason(error);
    }
  }

  /**
   * All pages of the list, or null when the page has moved on. A record that is
   * renamed, added or removed between two pages would be missing here, so the list
   * is read again until it is complete.
   */
  async function everyRecord(current: number): Promise<ValuedRecord[] | null> {
    for (let attempt = 0; attempt < 3; attempt += 1) {
      let found: ValuedRecord[] = [];
      let expected: number;
      let offset = 0;
      do {
        const answer = await api<ValuedRecordPage>(
          `/catalogue/values/records${valuesPath("", scope, {
            rest_of: restOnly ? by : "",
            limit: String(PAGE),
            offset: String(offset),
          })}`,
        );
        if (current !== request) return null;
        found = appendPage(found, answer.items, (item) => item.node_id);
        expected = answer.total;
        offset += PAGE;
      } while (offset < expected);
      if (found.length === expected) return found;
    }
    throw new Error(t("The records keep changing. Try again in a moment."));
  }

  const settle = (item: ValuedRecord) => (settled[item.node_id] = true);

  function details(item: ValuedRecord): string {
    return [
      [item.brand, item.model].filter(Boolean).join(" "),
      item.serial_number
        ? t("Serial no. {serialNumber}", {
            serialNumber: item.serial_number,
          })
        : "",
      item.purchase_date
        ? t("Bought {purchaseDate}", {
            purchaseDate: longDate(item.purchase_date),
          })
        : "",
    ]
      .filter(Boolean)
      .join(" · ");
  }
</script>

<svelte:head
  ><title
    >{t("Values {context} · Pandary", {
      context: [...covers.slice(-1), localToday()].join(" "),
    })}</title
  ></svelte:head
>

<div class="tools no-print">
  <a class="button" href={resolve(back)}><ArrowLeft size={16} /> {t("Back")}</a>
  {#if complete}
    <label class="photos"
      ><input type="checkbox" bind:checked={photos} /> {t("Photos")}</label
    >
    <button
      class="button primary"
      type="button"
      disabled={waiting > 0}
      onclick={() => window.print()}
      >{#if waiting}<LoaderCircle class="spin" size={16} />
        {t("Loading photos")}{:else}<Printer size={16} />
        {t("Print or save as PDF")}{/if}</button
    >
  {/if}
</div>

{#if problem}
  <LoadError
    message={t("Could not load the list.")}
    reason={problem}
    onretry={() => void load()}
  />
{:else if !complete}
  <p class="loading" role="status">
    <LoaderCircle class="spin" size={20} />
    {t("Putting the list together…")}
  </p>
{:else if values}
  <article class="sheet">
    <header>
      <h1>{t("Inventory with values")}</h1>
      <p>
        {$authState.session?.workspace.name}{#each covers as cover (cover)}
          · {cover}{/each}
      </p>
      <p>
        {t("{date} · {count, plural, one {# record} other {# records}}", {
          date: longDate(localToday()),
          count: items.length,
        })}
      </p>
    </header>
    <table>
      <thead>
        <tr>
          <th scope="col" colspan="2">{t("Record")}</th>
          {#each values.columns as column (column.key)}
            <th scope="col" class="money">{propertyName(column.name)}</th>
          {/each}
        </tr>
      </thead>
      {#each places as place (place.name)}
        <tbody>
          <tr class="place">
            <th scope="rowgroup" colspan={width}>{place.name}</th>
          </tr>
          {#each place.records as item (item.node_id)}
            <tr>
              <td class="photo">
                {#if photos && item.representative_media_id}
                  <img
                    src={mediaUrl(item.representative_media_id, "thumbnail")}
                    alt=""
                    onload={() => settle(item)}
                    onerror={() => settle(item)}
                  />
                {/if}
              </td>
              <td class="what">
                <strong>{recordName(item)}</strong>
                {#if item.code}<span class="code">{formatCode(item.code)}</span
                  >{/if}
                {#if details(item)}<small>{details(item)}</small>{/if}
              </td>
              {#each values.columns as column (column.key)}
                {@const value = item[column.key]}
                <td class="money">
                  {#if value}
                    {formatAmount(value.amount)}
                    {value.currency}
                    {#if value.basis === "estimate"}<small
                        >{t("estimate")}</small
                      >{/if}
                    {#if value.as_of && value.as_of !== item.purchase_date}<small
                        >{longDate(value.as_of)}</small
                      >{/if}
                  {/if}
                </td>
              {/each}
            </tr>
          {/each}
          {#if places.length > 1 && place.records.length > 1}
            <tr class="subtotal">
              <td colspan="2">{t("Subtotal")}</td>
              {#each values.columns as column (column.key)}
                <td class="money"
                  ><Amounts
                    sum={sumOf(
                      place.records,
                      column.key,
                      values.total[column.key],
                    )}
                  /></td
                >
              {/each}
            </tr>
          {/if}
        </tbody>
      {/each}
      <tbody class="total">
        <tr>
          <th scope="row" colspan="2">{t("Total")}</th>
          {#each values.columns as column (column.key)}
            <td class="money"
              ><Amounts
                sum={sumOf(items, column.key, values.total[column.key])}
              /></td
            >
          {/each}
        </tr>
      </tbody>
    </table>
  </article>
{/if}

<style>
  .tools {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.8rem;
    margin-bottom: 1.2rem;
  }
  .photos {
    display: inline-flex;
    align-items: center;
    gap: 0.45rem;
    margin-left: auto;
    font-size: 0.875rem;
  }
  .loading {
    display: flex;
    align-items: center;
    gap: 0.6rem;
    color: var(--muted);
  }
  .sheet {
    max-width: 56rem;
    margin: 0 auto;
    padding: 2.2rem clamp(1rem, 4vw, 2.6rem);
    border: 1px solid var(--line);
    background: var(--raised);
  }
  header {
    margin-bottom: 1.2rem;
  }
  h1 {
    margin-bottom: 0.4rem;
    font-size: 1.5rem;
  }
  header p {
    margin: 0;
    color: var(--muted);
    font-size: 0.875rem;
    overflow-wrap: anywhere;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.875rem;
    line-height: 1.4;
  }
  th,
  td {
    padding: 0.45rem 0.5rem 0.45rem 0;
    text-align: left;
    vertical-align: top;
  }
  thead th {
    border-bottom: 1.5px solid var(--ink);
    font-size: 0.8125rem;
    font-weight: 600;
  }
  tbody tr {
    border-bottom: 1px solid var(--line);
  }
  .place th {
    padding-top: 1.1rem;
    font-weight: 700;
    overflow-wrap: anywhere;
  }
  .photo {
    width: 3.4rem;
    padding-block: 0.35rem;
  }
  .photo img {
    display: block;
    width: 2.8rem;
    height: 2.8rem;
    border-radius: 0.25rem;
    object-fit: cover;
  }
  .what {
    overflow-wrap: anywhere;
  }
  .what strong {
    font-weight: 600;
  }
  .code {
    margin-left: 0.4rem;
    color: var(--muted);
    font-size: 0.75rem;
    white-space: nowrap;
  }
  small {
    display: block;
    color: var(--muted);
    font-size: 0.75rem;
  }
  .money {
    width: 1%;
    padding-right: 0;
    padding-left: 1.2rem;
    font-variant-numeric: tabular-nums;
    text-align: right;
    white-space: nowrap;
  }
  .subtotal td {
    font-weight: 600;
  }
  .total th,
  .total td {
    padding-top: 1rem;
    font-size: 1.05rem;
    font-weight: 700;
  }
  .total tr {
    border-bottom: 0;
  }
  @media print {
    .sheet {
      max-width: none;
      margin: 0;
      padding: 0;
      border: 0;
      background: none;
    }
    tr {
      break-inside: avoid;
    }
    .place,
    .place + tr {
      break-after: avoid;
    }
    .subtotal,
    .total {
      break-before: avoid;
    }
  }
</style>
