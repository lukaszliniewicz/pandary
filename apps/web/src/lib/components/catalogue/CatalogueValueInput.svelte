<script lang="ts">
  import { onDestroy } from "svelte";
  import { api } from "$lib/api/client";
  import type { FilterValueResponse } from "$lib/catalogueFilters";
  import { t } from "$lib/i18n";

  let {
    value = $bindable(""),
    label,
    context,
    field = "property",
    propertyKey,
  }: {
    value?: string;
    label: string;
    context: string;
    field?: "property" | "tag";
    propertyKey?: string;
  } = $props();

  const id = $props.id();
  let focused = $state(false);
  let suggestions: FilterValueResponse["suggestions"] = $state([]);
  let error = $state("");
  let generation = 0;
  let disposed = false;
  onDestroy(() => {
    disposed = true;
    generation += 1;
  });

  $effect(() => {
    // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Request-local builder; only the response becomes rendered state.
    const params = new URLSearchParams(context);
    params.set("field", field);
    if (propertyKey) params.set("key", propertyKey);
    params.set("q", value.trim());
    const current = ++generation;
    suggestions = [];
    error = "";
    if (!focused) return;
    const timer = window.setTimeout(() => {
      void (async () => {
        try {
          const response = await api<FilterValueResponse>(
            `/catalogue/filter-values?${params}`,
          );
          if (!disposed && generation === current)
            suggestions = response.suggestions;
        } catch {
          if (!disposed && generation === current)
            error = t("Suggestions unavailable. You can still enter a value.");
        }
      })();
    }, 220);
    return () => window.clearTimeout(timer);
  });
</script>

<div class="value-input">
  <input
    class="input"
    aria-label={label}
    aria-describedby={error ? `${id}-error` : undefined}
    list={`${id}-values`}
    maxlength="200"
    autocomplete="off"
    bind:value
    onfocus={() => (focused = true)}
    onblur={() => (focused = false)}
  />
  <datalist id={`${id}-values`}>
    {#each suggestions as suggestion (suggestion.value)}
      <option value={suggestion.value}
        >{t("{count, plural, one {# record} other {# records}}", {
          count: suggestion.count,
        })}</option
      >
    {/each}
  </datalist>
  {#if error}<small id={`${id}-error`} role="status">{error}</small>{/if}
</div>

<style>
  .value-input {
    display: grid;
    gap: 0.25rem;
    min-width: 0;
  }
  input {
    min-width: 0;
    width: 100%;
  }
  small {
    color: var(--muted);
    font-size: 0.72rem;
  }
</style>
