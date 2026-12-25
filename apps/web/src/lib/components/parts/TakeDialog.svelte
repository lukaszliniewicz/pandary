<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import { repeatableCommands } from "$lib/api/catalogueCommands";
  import type { LocationNode } from "$lib/api/types";
  import Dialog from "$lib/components/Dialog.svelte";
  import { changedMeanwhile } from "$lib/loans";
  import { isContainerNode, placePath } from "$lib/recordMoves";
  import { locale, t } from "$lib/i18n";

  interface Props {
    lot: { id: string; title: string; version: number; quantity: number };
    parentId: string | null;
    places: readonly LocationNode[];
    onclose: () => void;
    ontaken: (nodeId: string) => void;
  }

  const { lot, parentId, places, onclose, ontaken }: Props = $props();

  const uid = $props.id();
  let count = $state<number | null>(1);
  // svelte-ignore state_referenced_locally
  let to = $state(parentId ?? "");
  let busy = $state(false);
  let problem = $state("");
  const send = repeatableCommands();

  const most = $derived(lot.quantity - 1);
  const wrong = $derived(
    count !== null && Number.isInteger(count) && count >= 1 && count <= most
      ? ""
      : t("Take between 1 and {most}. To move all of it, move the record.", {
          most,
        }),
  );
  const destinations = $derived(
    places
      .filter(isContainerNode)
      .map((place) => ({ id: place.id, path: placePath(places, place.id) }))
      .sort((left, right) => left.path.localeCompare(right.path, locale())),
  );

  async function take(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (busy || wrong || count === null) return;
    busy = true;
    problem = "";
    try {
      const { results } = await send([
        {
          op: "take",
          node: lot.id,
          count,
          to: to || null,
          expected_version: lot.version,
        },
      ]);
      ontaken(results[0]!.node_id);
    } catch (error) {
      problem = changedMeanwhile(error);
    } finally {
      busy = false;
    }
  }
</script>

<Dialog
  labelledby={`${uid}-title`}
  align="top"
  {busy}
  onclose={() => onclose()}
>
  <form class="take card" onsubmit={take} novalidate>
    <header>
      <h2 id={`${uid}-title`}>
        {t("Take some out of “{title}”", { title: lot.title })}
      </h2>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close")}
        disabled={busy}
        onclick={onclose}><X size={18} /></button
      >
    </header>
    <p class="muted">
      {t(
        "They become a record of their own, with the same photos and details.",
      )}
    </p>
    <label class="field">
      <span>{t("How many of the {quantity}", { quantity: lot.quantity })}</span>
      <input
        class="input"
        type="number"
        inputmode="numeric"
        min="1"
        max={most}
        step="1"
        data-autofocus
        bind:value={count}
        disabled={busy}
      />
    </label>
    <label class="field">
      <span>{t("Put them in")}</span>
      <select class="select" bind:value={to} disabled={busy}>
        <option value="">{t("Loose / unassigned")}</option>
        {#each destinations as place (place.id)}
          <option value={place.id}>{place.path}</option>
        {/each}
      </select>
    </label>
    {#if wrong || problem}<p class="problem" role="alert">
        {wrong || problem}
      </p>{/if}
    <footer>
      <button
        class="button ghost"
        type="button"
        disabled={busy}
        onclick={onclose}>{t("Cancel")}</button
      >
      <button
        class="button primary"
        type="submit"
        disabled={busy || Boolean(wrong)}
        >{#if busy}<LoaderCircle class="spin" size={16} />{/if}
        {t("Take out")}</button
      >
    </footer>
  </form>
</Dialog>

<style>
  .take {
    display: grid;
    width: min(28rem, calc(100vw - 2rem));
    gap: 0.9rem;
    padding: 1.2rem;
  }
  header,
  footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.6rem;
  }
  footer {
    justify-content: flex-end;
  }
  h2 {
    margin: 0;
    overflow-wrap: anywhere;
    font-size: 1.1rem;
  }
  p {
    margin: 0;
  }
  .problem {
    color: var(--danger);
  }
</style>
