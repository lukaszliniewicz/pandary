<script lang="ts" module>
  import type { MovableRecord } from "$lib/recordMoves";

  /** A selected record, with what the form offers to take away from it. */
  export interface BulkEditRecord extends MovableRecord {
    kindKey: string;
    tags: string[];
    categories: { id: string; path: string }[];
  }
</script>

<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import { onDestroy } from "svelte";
  import type {
    AttributeDefinition,
    Category,
    Collection,
  } from "$lib/api/types";
  import {
    attributeDraftText,
    attributeValue,
    propertyDefaultUnit,
  } from "$lib/attributeDefinitions";
  import { newUuid } from "$lib/browserCrypto";
  import {
    applyBulkEdit,
    bulkErrorMessage,
    bulkProperties,
    changedSince,
    maybeSaved,
    previewBulkEdit,
    propertyChangedSince,
    type BulkChange,
    type BulkOutcome,
    type BulkPreview,
  } from "$lib/bulkEdit";
  import CatalogueValueInput from "$lib/components/catalogue/CatalogueValueInput.svelte";
  import PropertyValueInput from "$lib/components/catalogue/PropertyValueInput.svelte";
  import Dialog from "$lib/components/Dialog.svelte";
  import Rich from "$lib/components/Rich.svelte";
  import { locale, rich, t, type RichPart } from "$lib/i18n";
  import { categoryName, propertyName } from "$lib/i18n/builtInNames";

  interface Props {
    records: readonly BulkEditRecord[];
    categories: readonly Category[];
    /** Null while the server offers no collections. */
    collections: readonly Collection[] | null;
    definitions: readonly AttributeDefinition[];
    returnFocus?: HTMLElement | null;
    /** True when a change got no answer, so it may have been saved after all. */
    onclose: (maybeSaved: boolean) => void;
    onapplied: (outcome: BulkOutcome) => void;
    /** Loads the properties again, after one was revised somewhere else. */
    onstale: () => Promise<void>;
  }

  const {
    records,
    categories,
    collections,
    definitions,
    returnFocus = null,
    onclose,
    onapplied,
    onstale,
  }: Props = $props();

  type Kind = BulkChange["kind"];
  type Action = BulkChange["action"];
  const actions: Record<Kind, { value: Action; label: string }[]> = {
    category: [
      { value: "add", label: t("Add") },
      { value: "remove", label: t("Remove") },
      { value: "replace", label: t("Replace all with") },
    ],
    tag: [
      { value: "add", label: t("Add") },
      { value: "remove", label: t("Remove") },
    ],
    collection: [
      { value: "add", label: t("Add to") },
      { value: "remove", label: t("Remove from") },
    ],
    property: [
      { value: "set", label: t("Set") },
      { value: "clear", label: t("Clear") },
    ],
  };
  const NO_CATEGORY = "none";

  let kind = $state<Kind>("category");
  let action = $state<Action>("add");
  // The category, tag, collection or property key the change is about.
  let target = $state("");
  let draft = $state<string | undefined>("");
  let unit = $state<string | undefined>("");
  let replaceConfirmed = $state(false);
  // Offered once a preview kept confirmed values, and until the change differs.
  let offerReplace = $state(false);

  let checked = $state.raw<{ key: string; preview: BulkPreview } | null>(null);
  let working = $state<"checking" | "applying" | null>(null);
  let error = $state("");
  let notice = $state("");
  let unanswered = false;
  // One ID per preview: a repeated attempt after a lost answer is replayed.
  let operationId = newUuid();
  let checks = 0;
  let disposed = false;
  onDestroy(() => (disposed = true));

  const properties = $derived(
    bulkProperties(definitions, [
      ...new Set(records.map((record) => record.kindKey)),
    ]),
  );
  const definition = $derived(
    kind === "property"
      ? (properties.find((entry) => entry.key === target) ?? null)
      : null,
  );

  /** What the selected records have between them, with how many have it. */
  function present(
    values: (record: BulkEditRecord) => { value: string; label: string }[],
  ): { value: string; label: string; count: number }[] {
    const found: Record<string, { label: string; count: number }> = {};
    for (const record of records)
      for (const { value, label } of values(record))
        found[value] = { label, count: (found[value]?.count ?? 0) + 1 };
    return Object.entries(found)
      .map(([value, entry]) => ({ value, ...entry }))
      .sort((a, b) => a.label.localeCompare(b.label, locale()));
  }
  const presentCategories = $derived(
    present((record) =>
      record.categories.map(({ id, path }) => ({
        value: id,
        label: path.split(" / ").map(categoryName).join(" / "),
      })),
    ),
  );
  const presentTags = $derived(
    present((record) => record.tags.map((tag) => ({ value: tag, label: tag }))),
  );

  const draftResult = $derived.by(
    (): { change: BulkChange | null; problem: string } => {
      const ready = (change: BulkChange) => ({ change, problem: "" });
      const incomplete = { change: null, problem: "" };
      const chosen = target.trim();
      if (!chosen) return incomplete;
      if (kind === "category")
        return action === "replace"
          ? ready({
              kind,
              action,
              categoryId: chosen === NO_CATEGORY ? null : chosen,
            })
          : ready({
              kind,
              action: action as "add" | "remove",
              categoryId: chosen,
            });
      if (kind === "tag")
        return ready({ kind, action: action as "add" | "remove", tag: chosen });
      if (kind === "collection")
        return ready({
          kind,
          action: action as "add" | "remove",
          collectionId: chosen,
        });
      if (!definition) return incomplete;
      if (action === "clear") return ready({ kind, action, key: chosen });
      if (!attributeDraftText(draft)) return incomplete;
      try {
        return ready({
          kind,
          action: "set",
          key: chosen,
          revision: definition.revision,
          value: attributeValue(definition, draft),
          unit: unit || null,
          replaceConfirmed,
        });
      } catch (failure) {
        return {
          change: null,
          problem: failure instanceof Error ? failure.message : "",
        };
      }
    },
  );
  const change = $derived(draftResult.change);
  const changeKey = $derived(change ? JSON.stringify(change) : "");
  // A preview counts only for the change it was made for.
  const preview = $derived(
    checked && checked.key === changeKey ? checked.preview : null,
  );

  function choose(next: Kind): void {
    kind = next;
    chooseAction(actions[next][0]!.value);
  }
  function chooseAction(next: Action): void {
    // Set and Clear are about the same property; the other lists differ.
    if (
      kind !== "property" ||
      !properties.some((entry) => entry.key === target)
    )
      target = "";
    action = next;
    changed();
  }
  function chooseProperty(key: string): void {
    target = key;
    draft = "";
    const next = properties.find((entry) => entry.key === key);
    unit = next ? propertyDefaultUnit(next) : "";
    changed();
  }
  function changed(): void {
    replaceConfirmed = false;
    offerReplace = false;
    error = "";
    notice = "";
  }

  async function check(): Promise<void> {
    if (!change || working === "applying") return;
    const key = changeKey;
    const latest = ++checks;
    working = "checking";
    error = "";
    try {
      const result = await previewBulkEdit(change, records);
      if (disposed || latest !== checks) return;
      operationId = newUuid();
      checked = { key, preview: result };
      if (result.kept.length) offerReplace = true;
    } catch (failure) {
      if (disposed || latest !== checks) return;
      if (propertyChangedSince(failure)) await refreshProperty();
      else error = bulkErrorMessage(failure, records);
    } finally {
      if (latest === checks) working = null;
    }
  }

  /** The value stays, but its unit may mean something else now. */
  async function refreshProperty(): Promise<void> {
    await onstale();
    if (disposed) return;
    unit = definition ? propertyDefaultUnit(definition) : "";
    error = t(
      "This property was changed in the meantime, so nothing was saved. Check the value and its unit, then preview again.",
    );
  }

  async function apply(): Promise<void> {
    if (!preview?.changing.length || working) return;
    const sent = preview.changing.map(({ record }) => record);
    let recheck = false;
    working = "applying";
    error = "";
    notice = "";
    try {
      const outcome = await applyBulkEdit(preview, operationId);
      if (disposed) return;
      onapplied(outcome);
    } catch (failure) {
      if (disposed) return;
      recheck = changedSince(failure);
      if (recheck)
        notice = t(
          "Some of these records changed in the meantime, so nothing was saved. This is what would happen now.",
        );
      else if (propertyChangedSince(failure)) await refreshProperty();
      else error = bulkErrorMessage(failure, sent);
      if (maybeSaved(failure)) {
        unanswered = true;
        error += ` ${t("The change may have been saved. Trying again never makes it twice.")}`;
      }
    } finally {
      working = null;
    }
    if (recheck) await check();
  }

  function submit(event: SubmitEvent): void {
    event.preventDefault();
    if (!preview) void check();
  }

  /** “Red toolbox”, “Lamp” and 3 more */
  function names(list: readonly MovableRecord[]): string {
    const shown = list.slice(0, 3).map((record) => `“${record.title}”`);
    const rest = list.length - shown.length;
    if (rest)
      return t("{shown} and {rest} more", { shown: shown.join(", "), rest });
    return shown.length > 1
      ? t("{shown} and {shown2}", {
          shown: shown.slice(0, -1).join(", "),
          shown2: shown.at(-1),
        })
      : (shown[0] ?? "");
  }

  const takesAway = $derived(action === "remove" || action === "clear");
  function unchangedParts(count: number): RichPart[] {
    if (takesAway)
      return rich(
        "{count, plural, one {<strong>#</strong> does not have it} other {<strong>#</strong> do not have it}}",
        { count },
      );
    if (action === "replace")
      return rich(
        "{count, plural, one {<strong>#</strong> is already like that} other {<strong>#</strong> are already like that}}",
        { count },
      );
    return rich(
      "{count, plural, one {<strong>#</strong> already has it} other {<strong>#</strong> already have it}}",
      { count },
    );
  }
  function keptParts(count: number): RichPart[] {
    return rich(
      "{count, plural, one {<strong>#</strong> keeps another confirmed value} other {<strong>#</strong> keep another confirmed value}}",
      { count },
    );
  }
  function suggestionsParts(count: number): RichPart[] {
    if (action === "add")
      return rich(
        "{count, plural, one {<strong>#</strong> of them has it as a suggestion, which this confirms.} other {<strong>#</strong> of them have it as a suggestion, which this confirms.}}",
        { count },
      );
    if (takesAway)
      return rich(
        "{count, plural, one {<strong>#</strong> of them has an unchecked suggestion, which this removes.} other {<strong>#</strong> of them have an unchecked suggestion, which this removes.}}",
        { count },
      );
    if (kind === "category")
      return rich(
        "{count, plural, one {<strong>#</strong> of them has an unchecked suggestion, which this confirms or removes.} other {<strong>#</strong> of them have an unchecked suggestion, which this confirms or removes.}}",
        { count },
      );
    return rich(
      "{count, plural, one {<strong>#</strong> of them has an unchecked suggestion, which this replaces.} other {<strong>#</strong> of them have an unchecked suggestion, which this replaces.}}",
      { count },
    );
  }
  function losingText(count: number, list: readonly MovableRecord[]): string {
    return t(
      "{count, plural, one {# of them loses a confirmed value: {names}.} other {# of them lose a confirmed value: {names}.}}",
      { count, names: names(list) },
    );
  }
  // Taking a tag or a category away is what was asked; overwriting is not obvious.
  const showLosing = $derived(
    kind === "property" || (kind === "category" && action === "replace"),
  );
  const undoText = $derived.by(() => {
    if (!preview?.changing.length) return "";
    if (kind === "category" || kind === "property")
      return t("There is no Undo for this.");
    return preview.suggestions.length
      ? t("There is no Undo for this, because it changes suggestions too.")
      : "";
  });
</script>

{#snippet count(parts: RichPart[], list?: readonly MovableRecord[])}
  <li>
    <span
      ><Rich {parts} />{#if list?.length}<small>{names(list)}</small>{/if}</span
    >
  </li>
{/snippet}

<Dialog
  labelledby="bulk-dialog-title"
  busy={working !== null}
  align="top"
  {returnFocus}
  onclose={() => onclose(unanswered)}
>
  <form class="bulk-dialog card" onsubmit={submit}>
    <header>
      <h2 id="bulk-dialog-title">
        {t("Edit {count, plural, one {# record} other {# records}}", {
          count: records.length,
        })}
      </h2>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close")}
        disabled={working !== null}
        onclick={() => onclose(unanswered)}><X size={18} /></button
      >
    </header>

    <fieldset class="bulk-body" disabled={working !== null}>
      <div
        class="segmented bulk-kinds"
        role="group"
        aria-label={t("What to change")}
      >
        {#each [["category", t("Category")], ["tag", t("Tag")], ["collection", t("Collection")], ["property", t("Property")]] as const as [value, label] (value)}
          <button
            type="button"
            class:active={kind === value}
            aria-pressed={kind === value}
            disabled={value === "collection" && !collections}
            onclick={() => choose(value)}>{label}</button
          >
        {/each}
      </div>

      <div class="bulk-change">
        <label class="field"
          ><span>{t("Change")}</span><select
            class="select"
            bind:value={() => action, chooseAction}
            >{#each actions[kind] as entry (entry.value)}<option
                value={entry.value}>{entry.label}</option
              >{/each}</select
          ></label
        >
        {#if kind === "category"}
          <label class="field"
            ><span>{t("Category")}</span><select
              class="select"
              bind:value={target}
              onchange={changed}
              ><option value="" disabled>{t("Choose a category")}</option
              >{#if action === "remove"}{#each presentCategories as entry (entry.value)}<option
                    value={entry.value}>{entry.label} ({entry.count})</option
                  >{/each}{:else}{#if action === "replace"}<option
                    value={NO_CATEGORY}>{t("No category")}</option
                  >{/if}{#each categories as category (category.id)}<option
                    value={category.id}
                    >{category.full_path.map(categoryName).join(" / ")}</option
                  >{/each}{/if}</select
            ></label
          >
        {:else if kind === "tag" && action === "add"}
          <div class="field">
            <span>{t("Tag")}</span>
            <CatalogueValueInput
              bind:value={() => target, (next) => ((target = next), changed())}
              label={t("Tag")}
              field="tag"
              context="scope=everything&include_archived=true"
            />
          </div>
        {:else if kind === "tag"}
          <label class="field"
            ><span>{t("Tag")}</span><select
              class="select"
              bind:value={target}
              onchange={changed}
              ><option value="" disabled>{t("Choose a tag")}</option
              >{#each presentTags as entry (entry.value)}<option
                  value={entry.value}>{entry.label} ({entry.count})</option
                >{/each}</select
            ></label
          >
        {:else if kind === "collection"}
          <label class="field"
            ><span>{t("Collection")}</span><select
              class="select"
              bind:value={target}
              onchange={changed}
              ><option value="" disabled>{t("Choose a collection")}</option
              >{#each collections ?? [] as collection (collection.id)}<option
                  value={collection.id}>{collection.display_name}</option
                >{/each}</select
            ></label
          >
        {:else}
          <label class="field"
            ><span>{t("Property")}</span><select
              class="select"
              bind:value={() => target, chooseProperty}
              ><option value="" disabled>{t("Choose a property")}</option
              >{#each properties as property (property.key)}<option
                  value={property.key}
                  >{propertyName(property.display_name)}</option
                >{/each}</select
            ></label
          >
        {/if}
      </div>
      {#if (kind === "category" && action === "remove" && !presentCategories.length) || (kind === "tag" && action === "remove" && !presentTags.length)}
        <p class="bulk-hint">
          {kind === "category"
            ? t("None of these records has a category to remove.")
            : t("None of these records has a tag to remove.")}
        </p>
      {:else if kind === "property" && !properties.length}
        <p class="bulk-hint">
          {t(
            "There is no property that all of these kinds can have. Select records of one kind.",
          )}
        </p>
      {:else if kind === "collection" && collections?.length === 0}
        <p class="bulk-hint">{t("You have no collections yet.")}</p>
      {/if}
      {#if definition && action === "set"}
        <!-- A fresh input per property, so no half-typed value carries over. -->
        {#key definition.key}
          <div class="bulk-value">
            <PropertyValueInput
              {definition}
              bind:value={() => draft, (next) => ((draft = next), changed())}
              bind:unit={() => unit, (next) => ((unit = next), changed())}
            />
          </div>
        {/key}
      {/if}
    </fieldset>

    <div class="bulk-effect" aria-live="polite">
      {#if notice}<p class="bulk-notice">{notice}</p>{/if}
      {#if error}
        <p class="bulk-error" role="alert">{error}</p>
      {:else if working === "checking"}
        <p class="bulk-hint">
          <LoaderCircle class="spin" size={15} />
          {t("Working out what would change…")}
        </p>
      {:else if preview}
        <ul>
          <li>
            <strong>{preview.changing.length}</strong>
            <span
              >{t("will change")}{#if preview.changing.length}<details>
                  <summary>{t("Show which")}</summary>
                  <ul class="bulk-names">
                    {#each preview.changing as { record } (record.id)}<li>
                        {record.title}
                      </li>{/each}
                  </ul>
                </details>{/if}</span
            >
          </li>
          {#if preview.unchanged.length}{@render count(
              unchangedParts(preview.unchanged.length),
              preview.unchanged,
            )}{/if}
          {#if preview.kept.length}{@render count(
              keptParts(preview.kept.length),
              preview.kept,
            )}{/if}
        </ul>
        {#if showLosing && preview.losing.length}<p class="bulk-warning">
            {losingText(preview.losing.length, preview.losing)}
          </p>{/if}
        {#if preview.suggestions.length}<p>
            <Rich parts={suggestionsParts(preview.suggestions.length)} />
          </p>{/if}
        {#if undoText}<p class="bulk-hint">{undoText}</p>{/if}
      {:else}
        <p class="bulk-hint">
          {draftResult.problem ||
            t(
              "The preview shows what would change. Nothing is saved until you confirm it.",
            )}
        </p>
      {/if}
      {#if offerReplace}
        <label class="bulk-replace"
          ><input
            type="checkbox"
            bind:checked={
              () => replaceConfirmed,
              (next) => {
                replaceConfirmed = next;
                void check();
              }
            }
            disabled={working === "applying"}
          />
          {t("Replace confirmed values too")}</label
        >
      {/if}
    </div>

    <footer>
      <button
        class="button ghost"
        type="button"
        disabled={working !== null}
        onclick={() => onclose(unanswered)}>{t("Cancel")}</button
      >
      {#if preview}
        <!-- The second click of a double-click on Preview must not confirm. -->
        <button
          class="button primary"
          type="button"
          disabled={working !== null || !preview.changing.length}
          onclick={(event) => {
            if (event.detail < 2) void apply();
          }}
          >{#if working === "applying"}<LoaderCircle
              class="spin"
              size={16}
            />{/if}
          {preview.changing.length
            ? t("Change {count, plural, one {# record} other {# records}}", {
                count: preview.changing.length,
              })
            : t("Nothing to change")}</button
        >
      {:else}
        <button
          class="button primary"
          type="submit"
          disabled={working !== null || !change}
          >{#if working === "checking"}<LoaderCircle
              class="spin"
              size={16}
            />{/if}
          {t("Preview")}</button
        >
      {/if}
    </footer>
  </form>
</Dialog>

<style>
  .bulk-dialog {
    display: grid;
    grid-template-rows: auto minmax(0, 1fr) auto auto;
    width: min(100%, 34rem);
    max-height: calc(100dvh - 2rem);
    padding: 0;
    overflow: hidden;
    box-shadow: var(--shadow-md);
  }
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    padding: 0.85rem 1rem 0.6rem 1.15rem;
  }
  h2 {
    margin: 0;
    font-size: 1.05rem;
  }
  .bulk-body {
    display: grid;
    align-content: start;
    gap: 0.85rem;
    min-width: 0;
    margin: 0;
    padding: 0.25rem 1.15rem 1rem;
    border: 0;
    overflow-y: auto;
  }
  .bulk-kinds button {
    flex: 1;
  }
  .bulk-change {
    display: grid;
    grid-template-columns: minmax(8.5rem, 0.6fr) minmax(0, 1.4fr);
    gap: 0.65rem;
  }
  .bulk-change :global(.select),
  .bulk-value :global(.select),
  .bulk-value :global(.input) {
    width: 100%;
    min-width: 0;
  }
  .bulk-effect {
    display: grid;
    gap: 0.55rem;
    padding: 0.85rem 1.15rem;
    border-top: 1px solid var(--line);
    background: var(--canvas);
    font-size: 0.85rem;
    line-height: 1.45;
  }
  .bulk-effect p {
    margin: 0;
    overflow-wrap: anywhere;
  }
  .bulk-effect ul {
    display: grid;
    gap: 0.3rem;
    margin: 0;
    padding: 0;
    list-style: none;
  }
  .bulk-effect li {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    align-items: baseline;
  }
  .bulk-effect li :global(strong) {
    font-variant-numeric: tabular-nums;
  }
  .bulk-effect li small {
    display: block;
    color: var(--muted);
    overflow-wrap: anywhere;
  }
  .bulk-effect summary {
    width: fit-content;
    color: var(--muted);
    font-size: 0.8rem;
    cursor: pointer;
  }
  .bulk-effect .bulk-names {
    max-height: 11rem;
    padding: 0.3rem 0;
    overflow-y: auto;
  }
  .bulk-names li {
    display: block;
    color: var(--muted);
    font-size: 0.8rem;
    overflow-wrap: anywhere;
  }
  .bulk-hint {
    display: flex;
    align-items: center;
    gap: 0.4rem;
    margin: 0;
    color: var(--muted);
    font-size: 0.8rem;
  }
  .bulk-warning,
  .bulk-notice {
    padding: 0.5rem 0.7rem;
    border: 1px solid color-mix(in srgb, var(--warning) 45%, var(--line));
    border-radius: 0.6rem;
    background: var(--raised);
  }
  .bulk-error {
    color: var(--danger);
  }
  .bulk-replace {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    cursor: pointer;
  }
  footer {
    display: flex;
    justify-content: flex-end;
    gap: 0.5rem;
    padding: 0.75rem 1rem;
    border-top: 1px solid var(--line);
  }
  @media (max-width: 480px) {
    .bulk-change {
      grid-template-columns: 1fr;
    }
    footer .button {
      flex: 1;
    }
  }
</style>
