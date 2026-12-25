<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import { repeatableCommands } from "$lib/api/catalogueCommands";
  import type { FittedPart } from "$lib/api/types";
  import Dialog from "$lib/components/Dialog.svelte";
  import { changedMeanwhile } from "$lib/loans";
  import { takeApartCommands } from "$lib/parts";
  import { recordTitle } from "$lib/recordTitle";
  import { t } from "$lib/i18n";

  interface Props {
    whole: { id: string; title: string; version: number };
    parts: readonly FittedPart[];
    onclose: () => void;
    ondone: (archived: boolean) => void;
  }

  const { whole, parts, onclose, ondone }: Props = $props();

  const uid = $props.id();
  let archive = $state(true);
  let busy = $state(false);
  let problem = $state("");
  const send = repeatableCommands();

  async function takeApart(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (busy) return;
    busy = true;
    problem = "";
    try {
      await send(takeApartCommands(whole, parts, archive));
      ondone(archive);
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
  <form class="apart card" onsubmit={takeApart}>
    <header>
      <h2 id={`${uid}-title`}>
        {t("Take “{title}” apart", { title: whole.title })}
      </h2>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close")}
        disabled={busy}
        onclick={onclose}><X size={18} /></button
      >
    </header>
    <p class="muted">{t("Each part goes back to where it was kept before.")}</p>
    <ul>
      {#each parts as part (part.id)}
        <li>
          <span>{recordTitle(part.title, t("Part"))}</span>
          <small
            >{part.kept_before
              ? (part.kept_before.title ?? t("Unnamed place"))
              : t("No place yet, so it will be loose")}</small
          >
        </li>
      {/each}
    </ul>
    <label
      ><input type="checkbox" bind:checked={archive} disabled={busy} />
      {t("Archive “{title}” as taken apart", { title: whole.title })}</label
    >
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
        disabled={busy}
        data-autofocus
        >{#if busy}<LoaderCircle class="spin" size={16} />{/if}
        {t("Take apart")}</button
      >
    </footer>
  </form>
</Dialog>

<style>
  .apart {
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
    overflow-wrap: anywhere;
    font-size: 1.1rem;
  }
  p {
    margin: 0;
  }
  ul {
    margin: 0;
    padding: 0;
    list-style: none;
  }
  li {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    gap: 0.1rem 1rem;
    padding: 0.5rem 0;
    border-top: 1px solid var(--line);
    overflow-wrap: anywhere;
  }
  small {
    color: var(--muted);
  }
  label {
    display: flex;
    align-items: center;
    gap: 0.6rem;
    cursor: pointer;
  }
  input {
    width: 1.1rem;
    height: 1.1rem;
    flex: none;
    accent-color: var(--accent);
  }
  .problem {
    color: var(--danger);
  }
</style>
