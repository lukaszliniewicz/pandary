<script lang="ts">
  import type { AttributeDefinition } from "$lib/api/types";
  import {
    attributeIsEditable,
    propertyUnits,
  } from "$lib/attributeDefinitions";
  import MoneyValueInput from "$lib/components/catalogue/MoneyValueInput.svelte";
  import { isMoneyDefinition } from "$lib/money";
  import { t } from "$lib/i18n";
  import { propertyName } from "$lib/i18n/builtInNames";

  interface Props {
    definition: AttributeDefinition;
    /** The draft as text; see `attributeValue` for what the server gets. */
    value: string | undefined;
    unit: string | undefined;
    /** Marks a property that the record's category suggests. */
    suggested?: boolean;
    disabled?: boolean;
  }

  let {
    definition,
    value = $bindable(),
    unit = $bindable(),
    suggested = false,
    disabled = false,
  }: Props = $props();

  const schema = $derived(definition.value_schema);
  const options = $derived(
    Array.isArray(schema.enum)
      ? schema.enum.filter((item): item is string => typeof item === "string")
      : [],
  );
  const units = $derived(propertyUnits(definition));
  const helpId = $derived(`property-${definition.id}-help`);
</script>

{#if isMoneyDefinition(definition.key, definition.value_type, schema)}
  <MoneyValueInput
    label={propertyName(definition.display_name)}
    bind:value={() => value ?? "", (next) => (value = next)}
    allowEstimate={definition.key === "resale_value"}
    offerDate={definition.key !== "purchase_price"}
    {disabled}
  />
{:else}
  <label class="field">
    <span
      >{propertyName(definition.display_name)}{#if suggested}
        <small> {t("· Suggested")}</small>{/if}</span
    >
    {#if definition.value_type === "boolean"}
      <select class="select" bind:value {disabled}>
        <option value="">{t("Not set")}</option>
        <option value="true">{t("Yes")}</option>
        <option value="false">{t("No")}</option>
      </select>
    {:else if definition.value_type === "enum"}
      <select class="select" bind:value {disabled}>
        <option value="">{t("Not set")}</option>
        {#each options as option (option)}<option value={option}
            >{option}</option
          >{/each}
      </select>
    {:else if definition.value_type === "number"}
      <input
        class="input"
        type="number"
        min={typeof schema.minimum === "number" ? schema.minimum : undefined}
        max={typeof schema.maximum === "number" ? schema.maximum : undefined}
        step={schema.integer === true ? 1 : "any"}
        bind:value
        placeholder={t("Not set")}
        {disabled}
      />
      {#if units.length}
        <select
          class="select"
          aria-label={t("{property} unit", {
            property: propertyName(definition.display_name),
          })}
          bind:value={unit}
          {disabled}
        >
          {#each units as option (option)}<option value={option}
              >{option}</option
            >{/each}
        </select>
      {/if}
    {:else if definition.value_type === "date"}
      <input class="input" type="date" bind:value {disabled} />
    {:else if attributeIsEditable(definition)}
      <input
        class="input"
        bind:value
        placeholder={definition.value_type === "identifier"
          ? t("Identifier")
          : t("Not set")}
        {disabled}
      />
    {:else}
      <input
        class="input"
        {value}
        disabled
        aria-label={propertyName(definition.display_name)}
        aria-describedby={helpId}
      />
      <small id={helpId}>
        {t(
          "This specialised built-in value remains visible here but is edited by its dedicated workflow.",
        )}
      </small>
    {/if}
  </label>
{/if}

<style>
  small {
    color: var(--muted);
    font-size: 0.68rem;
  }
</style>
