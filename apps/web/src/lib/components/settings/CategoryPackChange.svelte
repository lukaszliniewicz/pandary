<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import { onMount } from "svelte";
  import { api, ApiError } from "$lib/api/client";
  import { newUuid } from "$lib/browserCrypto";
  import {
    categoryPackChangeGroups,
    type CategoryPackChangeKind,
  } from "$lib/categoryPacks";
  import type {
    CategoryPack,
    CategoryPackRemovalResult,
    CategoryPackUpdateResult,
  } from "$lib/api/types";
  import Dialog from "$lib/components/Dialog.svelte";
  import { notify } from "$lib/stores/toasts";
  import { t } from "$lib/i18n";
  import { categoryName } from "$lib/i18n/builtInNames";

  interface Props {
    pack: CategoryPack;
    change: CategoryPackChangeKind;
    onclose: () => void;
    onchanged: () => void;
  }

  const { pack, change, onclose, onchanged }: Props = $props();

  type Result = CategoryPackUpdateResult | CategoryPackRemovalResult;

  // One id for the whole dialog, so that a repeated press cannot run it twice.
  const operationId = newUuid();
  let preview = $state<Result | null>(null);
  let working = $state(true);
  let problem = $state("");

  const groups = $derived(preview ? categoryPackChangeGroups(preview) : []);
  const removing = $derived(change === "remove");

  const send = (dryRun: boolean, planDigest?: string) =>
    api<Result>(
      `/metadata/category-packs/${encodeURIComponent(pack.key)}/${change}`,
      {
        method: "POST",
        headers: { "Idempotency-Key": operationId },
        json: {
          operation_id: operationId,
          dry_run: dryRun,
          ...(planDigest ? { plan_digest: planDigest } : {}),
        },
      },
    );

  async function load(): Promise<void> {
    working = true;
    problem = "";
    try {
      preview = await send(true);
    } catch (error) {
      problem =
        error instanceof Error ? error.message : t("Could not check the pack");
    } finally {
      working = false;
    }
  }

  async function apply(): Promise<void> {
    working = true;
    problem = "";
    try {
      await send(false, preview?.plan_digest);
      notify(
        removing
          ? t("{name} removed.", {
              name: categoryName(pack.display_name),
            })
          : t("{name} is up to date.", {
              name: categoryName(pack.display_name),
            }),
        "positive",
      );
      onchanged();
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        // Shows the list as it is now, which the next press then confirms.
        await load();
        problem ||= error.message;
      } else {
        problem =
          error instanceof ApiError && error.status < 500
            ? error.message
            : t("Could not confirm the change. Trying again is safe.");
      }
    } finally {
      working = false;
    }
  }

  onMount(() => void load());
</script>

<Dialog
  labelledby="category-pack-change-title"
  busy={working && preview !== null}
  {onclose}
>
  <div class="modal card">
    <div class="card-header">
      <h2 id="category-pack-change-title">
        {removing
          ? t("Remove {name}", { name: categoryName(pack.display_name) })
          : t("Update {name}", { name: categoryName(pack.display_name) })}
      </h2>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close")}
        disabled={working && preview !== null}
        onclick={onclose}><X size={18} /></button
      >
    </div>
    <div class="body">
      <p class="muted small-copy">
        {#if removing}
          {t(
            "Categories that nothing uses are archived. The others stay as they are, and no record changes. Importing the pack again brings the archived ones back.",
          )}
        {:else}
          {t(
            "Only categories that are new in the pack are added. Nothing you renamed, moved or archived is touched.",
          )}
        {/if}
      </p>
      {#if working && !preview}
        <p class="muted" role="status">
          <LoaderCircle class="spin" size={16} />
          {t("Checking what would change…")}
        </p>
      {/if}
      {#each groups as group (group.title)}
        <section>
          <h3>{group.title} <span>{group.entries.length}</span></h3>
          <ul>
            {#each group.entries as entry (entry.category_id)}
              <li>
                <span>{entry.path.map(categoryName).join(" / ")}</span
                >{#if entry.why}<small>{entry.why}</small>{/if}
              </li>
            {/each}
          </ul>
        </section>
      {/each}
      {#if preview && !groups.length}<p>
          {removing
            ? t("The pack has no categories left here.")
            : t(
                "The pack brings no new categories. Updating only records the new version.",
              )}
        </p>{/if}
      {#if problem}<p class="problem" role="alert">{problem}</p>{/if}
      <div class="actions">
        <button
          class="button ghost"
          type="button"
          disabled={working && preview !== null}
          onclick={onclose}>{t("Cancel")}</button
        >
        {#if preview}<button
            class="button primary"
            type="button"
            disabled={working}
            onclick={() => void apply()}
            >{#if working}<LoaderCircle class="spin" size={16} />{/if}
            {removing ? t("Remove pack") : t("Update pack")}</button
          >{:else if problem}<button
            class="button"
            type="button"
            onclick={() => void load()}>{t("Try again")}</button
          >{/if}
      </div>
    </div>
  </div>
</Dialog>

<style>
  .modal {
    width: min(100%, 38rem);
    max-height: calc(100vh - 2rem);
    overflow: auto;
    box-shadow: var(--shadow-md);
  }
  .body {
    display: grid;
    gap: 1rem;
    padding: 1.2rem;
  }
  p {
    margin: 0;
  }
  h3 {
    margin: 0 0 0.35rem;
    font-size: 0.86rem;
  }
  h3 span {
    color: var(--muted);
    font-weight: 500;
  }
  ul {
    max-height: 16rem;
    margin: 0;
    padding: 0;
    overflow: auto;
    border: 1px solid var(--line);
    border-radius: 0.6rem;
    list-style: none;
  }
  li {
    display: grid;
    gap: 0.1rem;
    padding: 0.5rem 0.75rem;
    font-size: 0.82rem;
  }
  li + li {
    border-top: 1px solid var(--line);
  }
  small {
    color: var(--muted);
    font-size: 0.72rem;
  }
  .problem {
    color: var(--danger);
    font-size: 0.8rem;
  }
  .actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.5rem;
  }
</style>
