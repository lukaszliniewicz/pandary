<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import PackageOpen from "@lucide/svelte/icons/package-open";
  import X from "@lucide/svelte/icons/x";
  import { repeatableCommands } from "$lib/api/catalogueCommands";
  import { mediaUrl } from "$lib/api/client";
  import type { LocationNode } from "$lib/api/types";
  import Dialog from "$lib/components/Dialog.svelte";
  import { buildCommands, type PickedRecord } from "$lib/parts";
  import {
    batchErrorMessage,
    isContainerNode,
    placePath,
  } from "$lib/recordMoves";
  import { locale, t } from "$lib/i18n";

  interface Props {
    parts: readonly PickedRecord[];
    places: readonly LocationNode[];
    returnFocus?: HTMLElement | null;
    onclose: () => void;
    onbuilt: (nodeId: string, name: string) => void;
  }

  const {
    parts,
    places,
    returnFocus = null,
    onclose,
    onbuilt,
  }: Props = $props();

  const uid = $props.id();
  let name = $state("");
  let placeId = $state("");
  let busy = $state(false);
  let problem = $state("");
  const send = repeatableCommands();

  const destinations = $derived(
    places
      .filter(isContainerNode)
      .map((place) => ({ id: place.id, path: placePath(places, place.id) }))
      .sort((left, right) => left.path.localeCompare(right.path, locale())),
  );

  async function build(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    const title = name.trim();
    if (busy || !title) return;
    busy = true;
    problem = "";
    try {
      const { results } = await send(
        buildCommands(title, placeId || null, parts),
      );
      onbuilt(results[0]!.node_id, title);
    } catch (error) {
      // The first command makes the thing itself, so the parts start at the second.
      problem = batchErrorMessage(
        error,
        [{ id: "", title, parentId: null }, ...parts],
        t("It could not be made."),
      );
    } finally {
      busy = false;
    }
  }
</script>

<Dialog
  labelledby={`${uid}-title`}
  align="top"
  {busy}
  {returnFocus}
  onclose={() => onclose()}
>
  <form class="build card" onsubmit={build}>
    <header>
      <h2 id={`${uid}-title`}>
        {parts.length === 1
          ? t("Make something from this")
          : t("Make something from these {count}", { count: parts.length })}
      </h2>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close")}
        disabled={busy}
        onclick={onclose}><X size={18} /></button
      >
    </header>
    <label class="field">
      <span>{t("What is it now?")}</span>
      <input
        class="input"
        placeholder={t("Temperature sensor")}
        maxlength="320"
        required
        data-autofocus
        bind:value={name}
        disabled={busy}
      />
    </label>
    <label class="field">
      <span>{t("Where is it?")}</span>
      <select class="select" bind:value={placeId} disabled={busy}>
        <option value="">{t("Loose / unassigned")}</option>
        {#each destinations as place (place.id)}
          <option value={place.id}>{place.path}</option>
        {/each}
      </select>
    </label>
    <div>
      <p class="heading">{t("Its parts")}</p>
      <ul>
        {#each parts as part (part.id)}
          <li>
            <span class="photo">
              {#if part.photoId}<img
                  src={mediaUrl(part.photoId, "thumbnail")}
                  alt=""
                />{:else}<PackageOpen size={18} />{/if}
            </span>
            <span class="what">
              <strong>{part.title}</strong>
              {#if part.quantity > 1}<small
                  >{t("You have {quantity}. One is taken from them.", {
                    quantity: part.quantity,
                  })}</small
                >{/if}
            </span>
          </li>
        {/each}
      </ul>
    </div>
    <p class="muted">
      {t(
        "They leave their place and become parts. Each keeps its own record, and you can take it out again.",
      )}
    </p>
    {#if problem}<p class="problem" role="alert">{problem}</p>{/if}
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
        disabled={busy || !name.trim()}
        >{#if busy}<LoaderCircle class="spin" size={16} />{/if}
        {t("Make it")}</button
      >
    </footer>
  </form>
</Dialog>

<style>
  .build {
    display: grid;
    width: min(30rem, calc(100vw - 2rem));
    max-height: calc(100dvh - 4rem);
    gap: 0.9rem;
    padding: 1.2rem;
    overflow-y: auto;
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
    font-size: 1.1rem;
  }
  p {
    margin: 0;
  }
  .heading {
    margin-bottom: 0.3rem;
    font-weight: 600;
  }
  ul {
    margin: 0;
    padding: 0;
    list-style: none;
  }
  li {
    display: grid;
    grid-template-columns: 2.4rem minmax(0, 1fr);
    align-items: center;
    gap: 0.7rem;
    padding: 0.4rem 0;
  }
  .photo {
    display: grid;
    width: 2.4rem;
    height: 2.4rem;
    place-items: center;
    overflow: hidden;
    border-radius: 0.5rem;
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
  small {
    color: var(--muted);
  }
  .problem {
    color: var(--danger);
  }
</style>
