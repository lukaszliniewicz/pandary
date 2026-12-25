<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import Dialog from "$lib/components/Dialog.svelte";
  import type { LeftAs } from "$lib/api/types";
  import { FATES, LEFT_AS } from "$lib/parts";
  import { t } from "$lib/i18n";

  interface Props {
    title: string;
    partCount: number;
    busy: boolean;
    problem: string;
    onclose: () => void;
    onarchive: (reason: LeftAs | null) => void;
    /** Offered when the thing has parts worth keeping. */
    ontakeapart?: () => void;
  }

  const {
    title,
    partCount,
    busy,
    problem,
    onclose,
    onarchive,
    ontakeapart,
  }: Props = $props();

  const uid = $props.id();
  let reason = $state<LeftAs | "">("");
</script>

<Dialog
  labelledby={`${uid}-title`}
  align="top"
  {busy}
  onclose={() => onclose()}
>
  <form
    class="left-as card"
    onsubmit={(event) => {
      event.preventDefault();
      if (!busy) onarchive(reason || null);
    }}
  >
    <header>
      <h2 id={`${uid}-title`}>{t("Archive “{title}”", { title })}</h2>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close")}
        disabled={busy}
        onclick={onclose}><X size={18} /></button
      >
    </header>
    <fieldset disabled={busy}>
      <legend>{t("What happened to it?")}</legend>
      <label
        ><input type="radio" value="" bind:group={reason} data-autofocus />
        {t("Nothing in particular")}</label
      >
      {#each FATES as fate (fate)}
        <label
          ><input type="radio" value={fate} bind:group={reason} />
          {LEFT_AS[fate]}</label
        >
      {/each}
    </fieldset>
    <p class="muted">
      {t(
        "It leaves Find, Places and the totals. Its history stays, and you can restore it.",
      )}
    </p>
    {#if partCount}
      <p class="parts">
        {partCount === 1
          ? t("Its part goes with it.")
          : t("Its {partCount} parts go with it.", { partCount })}
        {#if ontakeapart}<button
            class="text-button"
            type="button"
            disabled={busy}
            onclick={ontakeapart}>{t("Take it apart instead")}</button
          >{/if}
      </p>
    {/if}
    {#if problem}<p class="problem" role="alert">{problem}</p>{/if}
    <footer>
      <button
        class="button ghost"
        type="button"
        disabled={busy}
        onclick={onclose}>{t("Cancel")}</button
      >
      <button class="button primary" type="submit" disabled={busy}
        >{#if busy}<LoaderCircle class="spin" size={16} />{/if}
        {t("Archive")}</button
      >
    </footer>
  </form>
</Dialog>

<style>
  .left-as {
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
  fieldset {
    display: grid;
    gap: 0.15rem;
    margin: 0;
    padding: 0;
    border: 0;
  }
  legend {
    margin-bottom: 0.35rem;
    padding: 0;
    font-weight: 600;
  }
  label {
    display: flex;
    min-height: 2.2rem;
    align-items: center;
    gap: 0.6rem;
    cursor: pointer;
  }
  input {
    width: 1.1rem;
    height: 1.1rem;
    accent-color: var(--accent);
  }
  .text-button {
    padding: 0;
    border: 0;
    background: transparent;
    color: var(--accent);
    font: inherit;
    font-weight: 600;
    text-decoration: underline;
    text-underline-offset: 0.18em;
    cursor: pointer;
  }
  .problem {
    color: var(--danger);
  }
</style>
