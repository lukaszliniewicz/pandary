<script lang="ts" module>
  // Drafts outlive this component: the page owns them while the filter panel
  // is closed and reopened, so new ids must stay unique across remounts.
  let nextId = 0;
</script>

<script lang="ts">
  import { resolve } from "$app/paths";
  import X from "@lucide/svelte/icons/x";
  import type { AttributeDefinition } from "$lib/api/types";
  import {
    filterOperators,
    offeredFilterDefinitions,
    type PropertyFilterDraft,
  } from "$lib/catalogueFilters";
  import {
    propertyUnits,
    propertyDefaultUnit,
  } from "$lib/attributeDefinitions";
  import CatalogueValueInput from "./CatalogueValueInput.svelte";
  import Rich from "$lib/components/Rich.svelte";
  import { rich, t } from "$lib/i18n";
  import { propertyName } from "$lib/i18n/builtInNames";

  let {
    drafts = $bindable([]),
    definitions,
    kind,
    contextFor,
    loading,
    error,
    retry,
  }: {
    drafts?: PropertyFilterDraft[];
    definitions: AttributeDefinition[];
    kind: string;
    contextFor: (key: string) => string;
    loading: boolean;
    error: string;
    retry: () => void;
  } = $props();
  const offered = $derived(offeredFilterDefinitions(definitions, kind));
  const available = $derived(
    offered.filter((entry) =>
      filterOperators(entry).some(
        (operator) =>
          !drafts.some(
            (row) => row.key === entry.key && row.operator === operator,
          ),
      ),
    ),
  );
  const operatorNames = {
    contains: t("Contains"),
    eq: t("Equals"),
    gte: t("At least / from"),
    lte: t("At most / until"),
  };
  function add(key: string): void {
    const definition = available.find((entry) => entry.key === key);
    if (!definition || drafts.length >= 12) return;
    const options = enumOptions(definition);
    const operators = filterOperators(definition);
    if (options.length) operators.reverse();
    const operator = operators.find(
      (op) => !drafts.some((row) => row.key === key && row.operator === op),
    );
    if (operator)
      drafts = [
        ...drafts,
        {
          id: `new-${++nextId}`,
          key,
          operator,
          value: "",
          unit: propertyDefaultUnit(definition),
        },
      ];
  }
  function enumOptions(definition: AttributeDefinition): string[] {
    const options = definition.value_schema.enum;
    return Array.isArray(options)
      ? options.filter((value): value is string => typeof value === "string")
      : [];
  }
</script>

<div class="property-filters">
  <div class="property-heading">
    <label class="field">
      <span>{t("Add property filter")}</span>
      <select
        class="select"
        disabled={loading || Boolean(error) || drafts.length >= 12}
        value=""
        onchange={(event) => {
          add(event.currentTarget.value);
          event.currentTarget.value = "";
        }}
      >
        <option value="">{t("Choose a property…")}</option>
        {#each available as definition (definition.key)}
          <option value={definition.key}
            >{propertyName(definition.display_name)}</option
          >
        {/each}
      </select>
    </label>
    <small
      ><Rich
        parts={rich(
          "Properties offered in <link>metadata settings</link> appear here.",
        )}
        >{#snippet link(text)}<a href={resolve("/settings?tab=Properties")}
            >{text}</a
          >{/snippet}</Rich
      ></small
    >
  </div>
  {#if error}
    <div class="property-error" role="status">
      {error}
      <button class="button ghost small" type="button" onclick={retry}
        >{t("Retry")}</button
      >
    </div>
  {/if}
  {#if drafts.some((draft) => {
    const definition = offered.find((entry) => entry.key === draft.key);
    return definition && propertyUnits(definition).length > 0;
  })}<p class="muted small-copy">
      {t("Numeric comparisons use the selected unit.")}
    </p>{/if}
  {#if drafts.length}
    <p class="property-help">
      {t(
        "Every condition must match. Add a number or date twice to set both bounds. Empty conditions are not applied.",
      )}
    </p>
  {/if}
  {#each drafts as draft (draft.id)}
    {@const definition = offered.find((entry) => entry.key === draft.key)}
    <div class="property-row">
      <span class="property-name"
        >{definition ? propertyName(definition.display_name) : draft.key}</span
      >
      {#if definition}
        <select
          class="select"
          aria-label={t("Comparison for {property}", {
            property: propertyName(definition.display_name),
          })}
          bind:value={draft.operator}
        >
          {#each filterOperators(definition) as operator (operator)}
            <option
              value={operator}
              disabled={drafts.some(
                (row) =>
                  row.id !== draft.id &&
                  row.key === draft.key &&
                  row.operator === operator,
              )}>{operatorNames[operator]}</option
            >
          {/each}
        </select>
        {#if definition.value_type === "number" || definition.value_type === "date"}
          <input
            class="input"
            type={definition.value_type === "number" ? "number" : "date"}
            step="any"
            aria-label={t("Value for {property}", {
              property: propertyName(definition.display_name),
            })}
            value={draft.value}
            oninput={(event) => (draft.value = event.currentTarget.value)}
          />
          {#if propertyUnits(definition).length}
            <select
              class="select"
              aria-label={t("{property} filter unit", {
                property: propertyName(definition.display_name),
              })}
              value={draft.unit || propertyDefaultUnit(definition)}
              onchange={(event) => (draft.unit = event.currentTarget.value)}
            >
              {#each propertyUnits(definition) as unit (unit)}<option
                  value={unit}>{unit}</option
                >{/each}
            </select>
          {/if}
        {:else if definition.value_type === "boolean"}
          <select
            class="select"
            aria-label={t("Value for {property}", {
              property: propertyName(definition.display_name),
            })}
            bind:value={draft.value}
          >
            <option value="">{t("Choose…")}</option><option value="true"
              >{t("Yes")}</option
            ><option value="false">{t("No")}</option>
          </select>
        {:else if definition.value_type === "enum" && enumOptions(definition).length && draft.operator === "eq"}
          <select
            class="select"
            aria-label={t("Value for {property}", {
              property: propertyName(definition.display_name),
            })}
            bind:value={draft.value}
          >
            <option value="">{t("Choose…")}</option>
            {#if draft.value && !enumOptions(definition).includes(draft.value)}<option
                value={draft.value}>{draft.value}</option
              >{/if}
            {#each enumOptions(definition) as value (value)}<option {value}
                >{value}</option
              >{/each}
          </select>
        {:else}
          <div class="property-value">
            <CatalogueValueInput
              bind:value={draft.value}
              label={t("Value for {property}", {
                property: propertyName(definition.display_name),
              })}
              propertyKey={draft.key}
              context={contextFor(draft.key)}
            />
          </div>
        {/if}
      {:else}
        <span class="unavailable"
          >{draft.value
            ? t(
                "{propertyValue} · This property is unavailable for the selected kind or its filter setting changed. Remove it or change the kind.",
                { propertyValue: draft.value },
              )
            : t(
                "No value · This property is unavailable for the selected kind or its filter setting changed. Remove it or change the kind.",
              )}</span
        >
      {/if}
      <button
        class="button ghost small remove-filter"
        type="button"
        aria-label={t("Remove {property} filter", {
          property: definition
            ? propertyName(definition.display_name)
            : draft.key,
        })}
        onclick={() => (drafts = drafts.filter((row) => row.id !== draft.id))}
        ><X size={17} /></button
      >
    </div>
  {/each}
</div>

<style>
  .property-filters {
    grid-column: 1 / -1;
    border-top: 1px solid var(--line);
    padding-top: 0.85rem;
    min-width: 0;
  }
  .property-heading {
    display: flex;
    gap: 1rem;
    align-items: end;
  }
  .property-heading .field {
    width: min(100%, 19rem);
  }
  small,
  .property-help {
    color: var(--muted);
    font-size: 0.73rem;
    line-height: 1.5;
  }
  .property-heading small {
    padding-bottom: 0.4rem;
  }
  .property-row {
    display: grid;
    grid-template-columns:
      minmax(7rem, 1fr) minmax(8rem, 1fr) minmax(0, 2fr)
      auto;
    align-items: center;
    gap: 0.65rem;
    padding: 0.6rem 0;
  }
  .property-name {
    font-size: 0.82rem;
    font-weight: 600;
    overflow-wrap: anywhere;
  }
  .property-value {
    min-width: 0;
  }
  .property-row input,
  .property-row select {
    width: 100%;
    min-width: 0;
  }
  .unavailable {
    grid-column: span 2;
    font-size: 0.76rem;
    color: var(--warning);
  }
  .property-error {
    color: var(--warning);
    font-size: 0.8rem;
  }
  .remove-filter {
    min-width: 2.5rem;
    min-height: 2.5rem;
  }
  @media (max-width: 640px) {
    .property-heading {
      align-items: stretch;
      flex-direction: column;
      gap: 0.25rem;
    }
    .property-heading .field {
      width: 100%;
    }
    .property-row {
      grid-template-columns: minmax(0, 1fr) 2.5rem;
      gap: 0.5rem;
      border-top: 1px solid var(--line);
    }
    .property-row select,
    .property-row input,
    .property-value,
    .property-row :global(input),
    .unavailable {
      grid-column: 1;
    }
    .remove-filter {
      grid-column: 2;
      grid-row: 1;
    }
  }
</style>
