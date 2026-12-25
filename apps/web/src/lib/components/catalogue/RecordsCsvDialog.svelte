<script lang="ts">
  import Download from "@lucide/svelte/icons/download";
  import X from "@lucide/svelte/icons/x";
  import type { AttributeDefinition } from "$lib/api/types";
  import { recordsCsvUrl } from "$lib/catalogueSearch";
  import Dialog from "$lib/components/Dialog.svelte";
  import { locale, t } from "$lib/i18n";
  import { propertyName } from "$lib/i18n/builtInNames";

  /** The server takes no more property columns than this. */
  const MAX_PROPERTIES = 60;

  interface Props {
    /** The parameters of the search whose records are exported. */
    params: URLSearchParams;
    filtered: boolean;
    definitions: AttributeDefinition[];
    onclose: () => void;
    onstart: () => void;
  }
  const { params, filtered, definitions, onclose, onstart }: Props = $props();

  let choosing = $state(false);
  let chosen = $state<string[]>([]);

  const words = $derived(params.get("q") ?? "");
  const byMeaning = $derived(
    Boolean(words) && params.get("search_mode") !== "lexical",
  );
  const properties = $derived.by(() => {
    const latest: Record<string, AttributeDefinition> = {};
    for (const definition of definitions) {
      const prior = latest[definition.key];
      if (
        definition.retired_at === null &&
        (!prior || definition.revision > prior.revision)
      )
        latest[definition.key] = definition;
    }
    return Object.values(latest).sort(
      (a, b) =>
        b.display_priority - a.display_priority ||
        a.display_name.localeCompare(b.display_name, locale()),
    );
  });
  // Columns follow the order of the list, not the order of the clicks.
  const columns = $derived(
    choosing
      ? properties.map(({ key }) => key).filter((key) => chosen.includes(key))
      : null,
  );
  const url = $derived(recordsCsvUrl(params, columns));
  const ready = $derived(!choosing || chosen.length > 0);
</script>

<Dialog
  labelledby="csv-dialog-title"
  describedby="csv-dialog-scope"
  onclose={() => onclose()}
>
  <div class="csv-dialog card">
    <header>
      <div>
        <h2 id="csv-dialog-title">{t("Export to a spreadsheet")}</h2>
        <p id="csv-dialog-scope">
          {#if filtered || words}{t(
              "Every record that matches your search and filters, one per row.",
            )}{:else}{t(
              "Every record in this list, one per row, including those not loaded yet.",
            )}{/if}
        </p>
      </div>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close")}
        onclick={onclose}><X size={18} /></button
      >
    </header>

    <div class="csv-body">
      {#if byMeaning}<p class="csv-note" role="note">
          {t(
            "The file has what a Words search finds for “{words}”. Matches by meaning are left out, because that list has no clear end.",
            { words },
          )}
        </p>{/if}
      <fieldset>
        <legend>{t("Properties")}</legend>
        <label
          ><input
            type="radio"
            name="csv-properties"
            value={false}
            bind:group={choosing}
          />
          {t("Every property these records use")}</label
        >
        <label
          ><input
            type="radio"
            name="csv-properties"
            value={true}
            bind:group={choosing}
            disabled={properties.length === 0}
          />
          {t("Only the ones I choose")}</label
        >
      </fieldset>
      {#if choosing}
        <div
          class="csv-properties"
          role="group"
          aria-label={t("Property columns")}
        >
          {#each properties as property (property.key)}
            <label
              ><input
                type="checkbox"
                value={property.key}
                bind:group={chosen}
                disabled={chosen.length >= MAX_PROPERTIES &&
                  !chosen.includes(property.key)}
              />
              {propertyName(property.display_name)}</label
            >
          {/each}
        </div>
      {/if}
      <p class="muted small-copy">
        {t(
          "ID, code, name, kind, description, place, category, tags, collections and dates are always there. The last column names the values that nobody has checked yet.",
        )}
      </p>
    </div>

    <footer>
      <button class="button ghost" type="button" onclick={onclose}
        >{t("Cancel")}</button
      >
      <!-- The dialog closes a moment later, once the browser has taken the link. -->
      {#if ready}<a
          class="button primary"
          href={url}
          rel="external"
          download
          onclick={() => setTimeout(onstart)}
          ><Download size={16} /> {t("Download CSV")}</a
        >{:else}<button class="button primary" type="button" disabled
          ><Download size={16} /> {t("Download CSV")}</button
        >{/if}
    </footer>
  </div>
</Dialog>

<style>
  .csv-dialog {
    display: grid;
    grid-template-rows: auto minmax(0, 1fr) auto;
    width: min(100%, 32rem);
    max-height: calc(100dvh - 2rem);
    padding: 0;
    overflow: hidden;
    box-shadow: var(--shadow-md);
  }
  header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 1rem;
    padding: 1rem 1rem 0.75rem 1.15rem;
  }
  h2 {
    margin: 0;
    font-size: 1.05rem;
  }
  header p {
    margin: 0.25rem 0 0;
    color: var(--muted);
    font-size: 0.8rem;
  }
  .csv-body {
    display: grid;
    align-content: start;
    gap: 0.9rem;
    padding: 0.25rem 1.15rem 1rem;
    overflow-y: auto;
  }
  .csv-body p {
    margin: 0;
  }
  .csv-note {
    padding: 0.65rem 0.8rem;
    border-radius: 0.6rem;
    background: var(--accent-wash);
    font-size: 0.8rem;
    line-height: 1.45;
  }
  fieldset {
    display: grid;
    gap: 0.55rem;
    margin: 0;
    padding: 0;
    border: 0;
  }
  legend {
    margin-bottom: 0.5rem;
    padding: 0;
    font-size: 0.85rem;
    font-weight: 690;
  }
  label {
    display: flex;
    align-items: center;
    gap: 0.55rem;
    font-size: 0.85rem;
    cursor: pointer;
  }
  .csv-properties {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(12rem, 1fr));
    gap: 0.55rem 1rem;
    max-height: 15rem;
    padding: 0.8rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    overflow-y: auto;
  }
  footer {
    display: flex;
    justify-content: flex-end;
    gap: 0.5rem;
    padding: 0.75rem 1rem;
    border-top: 1px solid var(--line);
  }
</style>
