<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import Dialog from "$lib/components/Dialog.svelte";
  import { changeCount, MAX_QUANTITY, type StockedRecord } from "$lib/stock";
  import { t } from "$lib/i18n";

  interface Props {
    record: StockedRecord;
    /** What the list asks for, as a start. */
    suggested: number;
    onclose: () => void;
    /** Reloads the count, also after it was taken back later. */
    onchange: () => void | Promise<void>;
  }

  const { record, suggested, onclose, onchange }: Props = $props();

  const uid = $props.id();
  // Kept as it was: a reload while the dialog is open must not make a second try after a
  // lost answer look like a new purchase.
  // svelte-ignore state_referenced_locally
  const opened = record;
  // svelte-ignore state_referenced_locally
  let count = $state<number | null>(Math.max(1, Math.ceil(suggested)));
  let saving = $state(false);

  const usable = $derived(
    count !== null &&
      Number.isInteger(count) &&
      count >= 1 &&
      count <= MAX_QUANTITY,
  );

  async function save(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (!usable || saving) return;
    saving = true;
    const saved = await changeCount(opened, count!, onchange);
    saving = false;
    if (saved) onclose();
  }
</script>

<Dialog
  labelledby={`${uid}-title`}
  align="top"
  busy={saving}
  onclose={() => onclose()}
>
  <form class="stock-dialog card" onsubmit={save}>
    <header>
      <h2 id={`${uid}-title`}>
        {t("Add to “{title}”", { title: opened.title })}
      </h2>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close")}
        disabled={saving}
        onclick={onclose}><X size={18} /></button
      >
    </header>
    <label class="field">
      <span>{t("How many did you get?")}</span>
      <input
        class="input"
        type="number"
        inputmode="numeric"
        min="1"
        max={MAX_QUANTITY}
        step="1"
        data-autofocus
        bind:value={count}
        disabled={saving}
      />
    </label>
    <footer>
      <button
        class="button ghost"
        type="button"
        disabled={saving}
        onclick={onclose}>{t("Cancel")}</button
      >
      <button class="button primary" type="submit" disabled={saving || !usable}
        >{#if saving}<LoaderCircle class="spin" size={16} />{/if}
        {t("Add")}</button
      >
    </footer>
  </form>
</Dialog>

<style>
  .stock-dialog {
    display: grid;
    width: min(24rem, calc(100vw - 2rem));
    gap: 1rem;
    padding: 1.2rem;
  }
  header,
  footer {
    display: flex;
    align-items: center;
    gap: 0.6rem;
  }
  header {
    justify-content: space-between;
  }
  footer {
    justify-content: flex-end;
  }
  h2 {
    margin: 0;
    overflow-wrap: anywhere;
    font-size: 1.1rem;
  }
</style>
