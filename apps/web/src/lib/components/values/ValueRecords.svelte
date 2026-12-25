<!--
  The records behind the totals, and those that have no value yet. A price can be
  typed straight into the second list, so that it can be worked through.
-->
<script lang="ts">
  import BookOpen from "@lucide/svelte/icons/book-open";
  import Check from "@lucide/svelte/icons/check";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import PackageOpen from "@lucide/svelte/icons/package-open";
  import { onDestroy, onMount, untrack } from "svelte";
  import { resolve } from "$app/paths";
  import { runCatalogueCommands } from "$lib/api/catalogueCommands";
  import { api, mediaUrl } from "$lib/api/client";
  import { appendPage } from "$lib/api/paging";
  import type {
    CatalogueValues,
    MoneyKey,
    ValuedRecord,
    ValuedRecordPage,
  } from "$lib/api/types";
  import LoadError, { failureReason } from "$lib/components/LoadError.svelte";
  import LoadMore from "$lib/components/LoadMore.svelte";
  import { notify } from "$lib/stores/toasts";
  import {
    formatAmount,
    placeLine,
    recordName,
    typedAmount,
    valuesPath,
    type ValueGrouping,
  } from "$lib/values";
  import { t } from "$lib/i18n";
  import { propertyName } from "$lib/i18n/builtInNames";

  interface Props {
    scope: URLSearchParams;
    columns: CatalogueValues["columns"];
    /** How many records have a value, and how many could have one. */
    valued: number;
    missing: number;
    restOf: ValueGrouping | null;
    /** The currency used most, offered for new prices. */
    currency: string | undefined;
    onvalued: () => void;
  }

  const { scope, columns, valued, missing, restOf, currency, onvalued }: Props =
    $props();

  const PAGE = 50;
  const CURRENCY = "pandary.values.currency";

  let withoutValue = $state(untrack(() => !valued && missing > 0));
  let items = $state<ValuedRecord[]>([]);
  let total = $state(0);
  let loading = $state(true);
  let problem = $state("");
  let request = 0;

  let key = $state<MoneyKey>(untrack(() => columns[0].key));
  let money = $state(untrack(() => remembered() ?? currency ?? ""));
  let typed = $state<Record<string, string>>({});
  let saved = $state<Record<string, string>>({});
  let saving = $state("");
  const currencyCode = $derived(money.trim().toUpperCase());

  onMount(() => void load(false));
  onDestroy(() => {
    request += 1;
  });

  function remembered(): string | null {
    try {
      return localStorage.getItem(CURRENCY);
    } catch {
      return null;
    }
  }

  async function load(append: boolean): Promise<void> {
    const current = ++request;
    loading = true;
    problem = "";
    if (!append) {
      items = [];
      saved = {};
    }
    // A record that has just been given a value is no longer in the server's list.
    const offset = items.filter((item) => !saved[item.node_id]).length;
    try {
      const answer = await api<ValuedRecordPage>(
        `/catalogue/values/records${valuesPath("", scope, {
          missing: withoutValue ? "true" : "",
          rest_of: restOf ?? "",
          limit: String(PAGE),
          offset: String(offset),
        })}`,
      );
      if (current !== request) return;
      items = appendPage(items, answer.items, (item) => item.node_id);
      total = answer.total + Object.keys(saved).length;
    } catch (error) {
      if (current === request) problem = failureReason(error);
    } finally {
      if (current === request) loading = false;
    }
  }

  function show(next: boolean): void {
    if (withoutValue === next) return;
    withoutValue = next;
    typed = {};
    void load(false);
  }

  async function save(event: SubmitEvent, item: ValuedRecord): Promise<void> {
    event.preventDefault();
    const text = typed[item.node_id]?.trim();
    // The next page starts after what is still without a value, so the two wait
    // for each other.
    if (!text || saving || loading) return;
    const amount = typedAmount(text);
    if (!amount) {
      notify(t("Type an amount such as 249.99 or 1200."), "warning");
      return;
    }
    if (!/^[A-Z]{3}$/.test(currencyCode)) {
      notify(
        t("Type the currency first, as three letters: PLN, EUR, GBP."),
        "warning",
      );
      return;
    }
    saving = item.node_id;
    try {
      const receipt = await runCatalogueCommands([
        {
          op: "set_property",
          node: item.node_id,
          key,
          value: { amount, currency: currencyCode, basis: "user_provided" },
          only_if_empty: true,
        },
      ]);
      if (receipt.results[0]?.kept_confirmed) {
        notify(
          t("{item} has been given a value elsewhere. I left it as it is.", {
            item: recordName(item),
          }),
          "warning",
        );
        typed = {};
        await load(false);
      } else {
        saved[item.node_id] = `${formatAmount(amount)} ${currencyCode}`;
        try {
          localStorage.setItem(CURRENCY, currencyCode);
        } catch {
          // Without storage the currency has to be typed again next time.
        }
      }
      onvalued();
    } catch (error) {
      notify(failureReason(error), "danger");
    } finally {
      saving = "";
    }
  }
</script>

{#if valued || missing || Object.keys(saved).length}
  <section class="card records" aria-label={t("Records")}>
    <div class="records-head">
      <h2>{withoutValue ? t("Without a value") : t("Records")}</h2>
      {#if valued && (missing || withoutValue)}
        <div class="segmented" role="group" aria-label={t("Which records")}>
          <button
            type="button"
            class:active={!withoutValue}
            aria-pressed={!withoutValue}
            onclick={() => show(false)}
            >{t("With a value {valued, number}", { valued })}</button
          >
          <button
            type="button"
            class:active={withoutValue}
            aria-pressed={withoutValue}
            onclick={() => show(true)}
            >{t("Without {missing, number}", { missing })}</button
          >
        </div>
      {/if}
    </div>
    {#if withoutValue && items.length}
      <div class="entry">
        {#if columns.length > 1}
          <label
            >{t("What you type is the")}
            <select class="select" bind:value={key}>
              {#each columns as column (column.key)}
                <option value={column.key}>{propertyName(column.name)}</option>
              {/each}
            </select></label
          >
        {/if}
        <label
          >{columns.length > 1
            ? t("in")
            : t("{name} in", { name: propertyName(columns[0].name) })}
          <input
            class="input currency"
            bind:value={money}
            aria-label={t("Currency")}
            placeholder="PLN"
            maxlength="3"
            autocapitalize="characters"
            spellcheck="false"
          /></label
        >
        <span class="muted">{t("Enter saves it.")}</span>
      </div>
    {/if}
    {#if problem}
      <div class="records-problem">
        <LoadError
          message={t("Could not load the records.")}
          reason={problem}
          onretry={() => void load(items.length > 0)}
          retrying={loading}
          stale={items.length > 0}
        />
      </div>
    {/if}
    <ul>
      {#each items as item (item.node_id)}
        <li>
          <a href={resolve("/catalogue/[id]", { id: item.node_id })}>
            <span class="photo">
              {#if item.representative_media_id}
                <img
                  src={mediaUrl(item.representative_media_id, "thumbnail")}
                  alt=""
                  loading="lazy"
                />
              {:else if item.kind_key === "book"}<BookOpen size={18} />
              {:else}<PackageOpen size={18} />{/if}
            </span>
            <span class="what">
              <strong>{recordName(item)}</strong>
              <small>{placeLine(item) || t("Loose / unassigned")}</small>
            </span>
          </a>
          {#if !withoutValue}
            {#each columns as column (column.key)}
              {@const value = item[column.key]}
              <span class="value" class:empty={!value}>
                {#if value}
                  <span class="visually-hidden"
                    >{propertyName(column.name)}:</span
                  >
                  {formatAmount(value.amount)}
                  {value.currency}
                  <small
                    >{value.basis === "estimate"
                      ? t("{name}, estimate", {
                          name: propertyName(column.name),
                        })
                      : propertyName(column.name)}</small
                  >
                {/if}
              </span>
            {/each}
          {:else if saved[item.node_id]}
            <span class="saved" role="status"
              ><Check size={15} aria-hidden="true" />
              {saved[item.node_id]}</span
            >
          {:else}
            <form onsubmit={(event) => void save(event, item)}>
              <input
                class="input"
                inputmode="decimal"
                autocomplete="off"
                bind:value={typed[item.node_id]}
                aria-label={t("{name} of {item}", {
                  name: propertyName(
                    columns.find((column) => column.key === key)?.name ?? "",
                  ),
                  item: recordName(item),
                })}
                placeholder="0.00"
              />
              <button
                class="button small"
                type="submit"
                disabled={Boolean(saving) ||
                  loading ||
                  !typed[item.node_id]?.trim()}
                aria-label={t("Save the value of {item}", {
                  item: recordName(item),
                })}
                >{#if saving === item.node_id}<LoaderCircle
                    class="spin"
                    size={15}
                  />{:else}{t("Save")}{/if}</button
              >
            </form>
          {/if}
        </li>
      {/each}
    </ul>
    {#if loading && !items.length}
      <p class="records-loading" role="status">
        <LoaderCircle class="spin" size={18} />
        {t("Loading records…")}
      </p>
    {:else if !items.length && !problem}
      <p class="records-loading">{t("Everything here has a value.")}</p>
    {/if}
    <div class="records-more">
      <LoadMore
        shown={items.length}
        {total}
        hasMore={items.length < total}
        loading={loading || Boolean(saving)}
        onmore={() => void load(true)}
      />
    </div>
  </section>
{/if}

<style>
  .records {
    margin-top: 1rem;
  }
  .records-head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 0.6rem;
    padding: 0.85rem 1.1rem;
  }
  h2 {
    font-size: 1rem;
  }
  .entry {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.5rem;
    padding: 0 1.1rem 0.85rem;
    font-size: 0.875rem;
  }
  .entry label {
    display: inline-flex;
    align-items: center;
    gap: 0.5rem;
  }
  .entry .select {
    width: auto;
  }
  .entry .currency {
    width: 4.6rem;
    text-transform: uppercase;
  }
  .currency::placeholder {
    color: var(--faint);
  }
  .records-problem {
    padding: 0 1.1rem 0.85rem;
  }
  ul {
    margin: 0;
    padding: 0;
    list-style: none;
  }
  li {
    display: flex;
    align-items: center;
    gap: 0.6rem;
    padding: 0.55rem 1.1rem;
    border-top: 1px solid var(--line);
  }
  li a {
    display: grid;
    min-width: 0;
    flex: 1;
    grid-template-columns: 2.6rem minmax(0, 1fr);
    align-items: center;
    gap: 0.75rem;
  }
  li a:hover strong {
    text-decoration: underline;
  }
  .photo {
    display: grid;
    width: 2.6rem;
    height: 2.6rem;
    place-items: center;
    overflow: hidden;
    border-radius: 0.55rem;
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
  .what strong {
    font-weight: 600;
  }
  small {
    color: var(--muted);
    font-size: 0.75rem;
  }
  .value {
    display: grid;
    width: 11rem;
    flex: none;
    justify-items: end;
    font-variant-numeric: tabular-nums;
    text-align: right;
  }
  form {
    display: flex;
    flex: none;
    gap: 0.4rem;
  }
  form .input {
    width: 7.5rem;
    text-align: right;
  }
  .saved {
    display: inline-flex;
    align-items: center;
    gap: 0.35rem;
    color: var(--positive);
    font-variant-numeric: tabular-nums;
    font-weight: 600;
  }
  .records-loading {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin: 0;
    padding: 0.9rem 1.1rem;
    border-top: 1px solid var(--line);
    color: var(--muted);
  }
  .records-more {
    padding: 0 1.1rem;
    border-top: 1px solid var(--line);
  }
  .records-more:not(:has(*)) {
    display: none;
  }
  @media (max-width: 680px) {
    li {
      flex-wrap: wrap;
    }
    li a {
      flex-basis: 100%;
    }
    .value {
      width: auto;
      margin-left: 3.35rem;
      justify-items: start;
      text-align: left;
    }
    .value + .value {
      margin-left: 1rem;
    }
    .value.empty {
      display: none;
    }
    .value.empty + .value {
      margin-left: 3.35rem;
    }
    form,
    .saved {
      margin-left: 3.35rem;
    }
  }
</style>
