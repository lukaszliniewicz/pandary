<script lang="ts">
  import Dialog from "$lib/components/Dialog.svelte";
  import ArrowDown from "@lucide/svelte/icons/arrow-down";
  import ArrowUp from "@lucide/svelte/icons/arrow-up";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Save from "@lucide/svelte/icons/save";
  import X from "@lucide/svelte/icons/x";
  import { onDestroy, onMount } from "svelte";
  import { api, ApiError } from "$lib/api/client";
  import type { AttributeDefinition, Category } from "$lib/api/types";
  import {
    categoryPropertyRequest,
    type CategoryProperties,
    type CategoryPropertyDraft,
  } from "$lib/categoryProperties";
  import { newUuid } from "$lib/browserCrypto";
  import { authState } from "$lib/stores/auth";
  import { t } from "$lib/i18n";
  import { categoryName, propertyName } from "$lib/i18n/builtInNames";

  const {
    category,
    onclose,
    onchanged,
  }: {
    category: Category;
    onclose: () => void;
    onchanged: () => void | Promise<void>;
  } = $props();
  let definitions = $state<AttributeDefinition[]>([]);
  let rows = $state<CategoryPropertyDraft[]>([]);
  let revision = $state(1);
  let loading = $state(true);
  let saving = $state(false);
  let error = $state("");
  let nextDefinition = $state("");
  let pending = $state<ReturnType<typeof categoryPropertyRequest> | null>(null);
  let disposed = false;
  let generation = 0;
  const canManage = $derived(
    $authState.status === "authenticated" &&
      ["owner", "admin"].includes($authState.session.role),
  );
  const blocked = $derived(loading || saving || pending !== null || !canManage);
  const available = $derived(
    definitions.filter(
      (definition) => !rows.some((row) => row.definitionId === definition.id),
    ),
  );

  function identity(): string {
    return $authState.status === "authenticated"
      ? JSON.stringify([
          $authState.session.account_id,
          $authState.session.workspace_id,
          $authState.session.session_id,
          $authState.session.role,
        ])
      : $authState.status;
  }

  async function load(): Promise<void> {
    const request = ++generation;
    const owner = identity();
    const current = () =>
      !disposed && request === generation && owner === identity();
    loading = true;
    error = "";
    try {
      const [fields, active] = await Promise.all([
        api<CategoryProperties>(
          `/metadata/categories/${category.id}/properties?inherited=false`,
        ),
        api<AttributeDefinition[]>("/metadata/attribute-definitions"),
      ]);
      if (!current()) return;
      definitions = active;
      revision = fields.category_revision;
      rows = fields.properties.map((field) => ({
        definitionId: field.definition_id,
        inherited: field.inherited,
      }));
      pending = null;
    } catch (failure) {
      if (current())
        error =
          failure instanceof Error
            ? failure.message
            : t("Could not load suggestions.");
    } finally {
      if (current()) loading = false;
    }
  }

  function move(index: number, step: number): void {
    if (blocked || index + step < 0 || index + step >= rows.length) return;
    const next = [...rows];
    [next[index], next[index + step]] = [next[index + step]!, next[index]!];
    rows = next;
  }

  async function save(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (loading || saving || disposed || !canManage) return;
    const owner = identity();
    const request =
      pending ?? categoryPropertyRequest(revision, newUuid(), rows);
    pending = request;
    saving = true;
    error = "";
    try {
      await api<CategoryProperties>(
        `/metadata/categories/${category.id}/properties`,
        { method: "PUT", json: request },
      );
      if (disposed || owner !== identity()) return;
      pending = null;
      await onchanged();
      if (!disposed && owner === identity()) onclose();
    } catch (failure) {
      if (disposed || owner !== identity()) return;
      if (failure instanceof ApiError && failure.status < 500) pending = null;
      error =
        failure instanceof ApiError && failure.status === 409
          ? t(
              "This category changed. Reload its suggestions before saving again.",
            )
          : failure instanceof Error
            ? failure.message
            : t("Could not save suggestions. Retry to reuse the same request.");
    } finally {
      if (!disposed && owner === identity()) saving = false;
    }
  }

  onMount(() => {
    void load();
  });
  onDestroy(() => {
    disposed = true;
    generation += 1;
  });
</script>

<Dialog
  labelledby="category-fields-title"
  closeOnBackdrop={false}
  busy={saving}
  {onclose}
>
  <div class="modal card field-editor">
    <header class="card-header">
      <div>
        <h2 id="category-fields-title">
          {t("{name}: suggested properties", {
            name: categoryName(category.display_name),
          })}
        </h2>
        <p class="muted small-copy">
          {t(
            "Optional prompts for useful details. Existing values stay available.",
          )}
        </p>
      </div>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close suggested properties")}
        disabled={saving}
        data-autofocus
        onclick={onclose}><X size={18} /></button
      >
    </header>
    <form onsubmit={save}>
      {#if loading}<p role="status">
          <LoaderCircle class="spin" size={18} />
          {t("Loading suggestions…")}
        </p>{/if}
      {#if error}<p class="error-copy" role="alert">{error}</p>{/if}
      {#each rows as row, index (row.definitionId)}
        {@const definition = definitions.find(
          (item) => item.id === row.definitionId,
        )}
        <div class="suggestion-row">
          <div>
            <strong
              >{definition
                ? propertyName(definition.display_name)
                : t("Unavailable property")}</strong
            ><label class="check-row"
              ><input
                type="checkbox"
                bind:checked={row.inherited}
                disabled={blocked}
              />
              {t("Suggest for child categories")}</label
            >
          </div>
          <div class="row-actions">
            <button
              class="icon-button small"
              type="button"
              aria-label={definition
                ? t("Move {name} up", {
                    name: propertyName(definition.display_name),
                  })
                : t("Move property up")}
              disabled={blocked || index === 0}
              onclick={() => move(index, -1)}><ArrowUp size={16} /></button
            >
            <button
              class="icon-button small"
              type="button"
              aria-label={definition
                ? t("Move {name} down", {
                    name: propertyName(definition.display_name),
                  })
                : t("Move property down")}
              disabled={blocked || index === rows.length - 1}
              onclick={() => move(index, 1)}><ArrowDown size={16} /></button
            >
            <button
              class="icon-button small"
              type="button"
              aria-label={definition
                ? t("Remove {name} suggestion", {
                    name: propertyName(definition.display_name),
                  })
                : t("Remove property suggestion")}
              disabled={blocked}
              onclick={() =>
                (rows = rows.filter(
                  (entry) => entry.definitionId !== row.definitionId,
                ))}><X size={16} /></button
            >
          </div>
        </div>
      {/each}
      <label class="field"
        ><span>{t("Add a suggested property")}</span><select
          class="select"
          bind:value={nextDefinition}
          disabled={blocked || rows.length >= 50}
          onchange={() => {
            if (nextDefinition)
              rows = [
                ...rows,
                { definitionId: nextDefinition, inherited: true },
              ];
            nextDefinition = "";
          }}
          ><option value="">{t("Choose a property")}</option
          >{#each available as definition (definition.id)}<option
              value={definition.id}
              >{propertyName(definition.display_name)}</option
            >{/each}</select
        ></label
      >
      <p class="muted small-copy">
        {t(
          "Properties suggested by a parent are inherited automatically. Configure which properties appear as filters in Properties settings.",
        )}
      </p>
      <div class="form-actions">
        <button
          class="button ghost"
          type="button"
          disabled={saving}
          onclick={() => void load()}>{t("Reload")}</button
        ><button
          class="button primary"
          type="submit"
          disabled={loading || saving || !canManage}
          >{#if saving}<LoaderCircle class="spin" size={16} />{:else}<Save
              size={16}
            />{/if}
          {pending ? t("Retry save") : t("Save suggestions")}</button
        >
      </div>
    </form>
  </div>
</Dialog>

<style>
  .field-editor {
    width: min(100%, 44rem);
    max-height: calc(100dvh - 2rem);
    overflow: auto;
    overscroll-behavior: contain;
    box-shadow: var(--shadow-md);
  }
  form {
    display: grid;
    gap: 1rem;
    padding: 1.25rem;
  }
  .suggestion-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    padding-block: 0.5rem;
    border-bottom: 1px solid var(--line);
  }
  .suggestion-row > div:first-child {
    min-width: 0;
  }
  .row-actions {
    flex-shrink: 0;
  }
  .row-actions,
  .check-row,
  .form-actions {
    display: flex;
    align-items: center;
    gap: 0.5rem;
  }
  .check-row {
    font-size: 0.8rem;
    margin-top: 0.3rem;
  }
  .form-actions {
    justify-content: flex-end;
  }
  .error-copy {
    color: var(--danger);
  }
  @media (max-width: 480px) {
    .suggestion-row {
      align-items: flex-start;
      gap: 0.5rem;
    }
    .row-actions {
      gap: 0.15rem;
    }
  }
</style>
