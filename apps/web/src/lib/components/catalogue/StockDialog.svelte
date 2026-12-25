<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import { runCatalogueCommands } from "$lib/api/catalogueCommands";
  import { ApiError } from "$lib/api/client";
  import type { CatalogueCommand } from "$lib/api/types";
  import { newUuid } from "$lib/browserCrypto";
  import Dialog from "$lib/components/Dialog.svelte";
  import { failureReason } from "$lib/components/LoadError.svelte";
  import { changedMeanwhile } from "$lib/loans";
  import { MAX_QUANTITY, type Stock } from "$lib/stock";
  import { notify } from "$lib/stores/toasts";
  import { t } from "$lib/i18n";

  interface Props {
    record: { id: string; title: string; version: number };
    stock: Stock;
    onclose: () => void;
    onsaved: () => void;
    /** Nothing was saved, because the record changed since it was read. */
    onstale: () => void;
  }

  const { record, stock, onclose, onsaved, onstale }: Props = $props();

  const uid = $props.id();
  // The fields start from these numbers, so what changed and the version go by them too,
  // whatever a reload brings while the dialog is open.
  // svelte-ignore state_referenced_locally
  const opened = { ...stock, version: record.version };
  // svelte-ignore state_referenced_locally
  let quantity = $state<number | null>(stock.quantity ?? 1);
  // svelte-ignore state_referenced_locally
  let minimum = $state<number | null>(stock.minimum);
  // svelte-ignore state_referenced_locally
  let toBuy = $state<number | null>(stock.toBuy);
  let saving = $state(false);
  let problem = $state("");
  // The same values sent again after a lost answer are replayed, not refused.
  let attempt = { content: "", operationId: "" };

  const whole = (value: number | null, least: number): boolean =>
    value === null ||
    (Number.isInteger(value) && value >= least && value <= MAX_QUANTITY);
  const wrong = $derived(
    quantity === null
      ? t("Say how many you have. 0 is fine.")
      : whole(quantity, 0) && whole(minimum, 1) && whole(toBuy, 1)
        ? ""
        : t("Use whole numbers."),
  );

  function changes(): CatalogueCommand[] {
    const wanted = [
      { key: "quantity", now: opened.quantity, next: quantity },
      { key: "minimum_quantity", now: opened.minimum, next: minimum },
      { key: "to_buy", now: opened.toBuy, next: toBuy },
    ].filter(({ now, next }) => now !== next);
    return wanted.map(({ key, next }, index) => ({
      node: record.id,
      // The first command checks the version; the ones after it have moved it on.
      ...(index ? {} : { expected_version: opened.version }),
      ...(next === null
        ? { op: "clear_property", key }
        : { op: "set_property", key, value: next }),
    }));
  }

  async function save(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (wrong || saving) return;
    const commands = changes();
    if (!commands.length) return onclose();
    const content = JSON.stringify(commands);
    if (attempt.content !== content)
      attempt = { content, operationId: newUuid() };
    saving = true;
    problem = "";
    try {
      await runCatalogueCommands(commands, {
        operationId: attempt.operationId,
      });
      onsaved();
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        notify(changedMeanwhile(error), "danger");
        onstale();
      } else problem = failureReason(error);
    } finally {
      saving = false;
    }
  }
</script>

<Dialog
  labelledby={`${uid}-title`}
  align="top"
  busy={saving}
  onclose={() => onclose()}
>
  <form class="stock-dialog card" onsubmit={save} novalidate>
    <header>
      <h2 id={`${uid}-title`}>
        {t("Stock of “{title}”", { title: record.title })}
      </h2>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close")}
        disabled={saving}
        onclick={onclose}><X size={18} /></button
      >
    </header>
    <div class="numbers">
      <label class="field">
        <span>{t("You have")}</span>
        <input
          class="input"
          type="number"
          inputmode="numeric"
          min="0"
          max={MAX_QUANTITY}
          step="1"
          data-autofocus
          bind:value={quantity}
          disabled={saving}
        />
      </label>
      <label class="field">
        <span>{t("Keep at least")}</span>
        <input
          class="input"
          type="number"
          inputmode="numeric"
          min="1"
          max={MAX_QUANTITY}
          step="1"
          aria-describedby={`${uid}-minimum`}
          bind:value={minimum}
          disabled={saving}
        />
      </label>
    </div>
    <p class="muted" id={`${uid}-minimum`}>
      {t("With fewer than that, it goes on your shopping list.")}
    </p>
    <label class="field">
      <span>{t("To buy anyway")}</span>
      <input
        class="input"
        type="number"
        inputmode="numeric"
        min="1"
        max={MAX_QUANTITY}
        step="1"
        aria-describedby={`${uid}-buy`}
        bind:value={toBuy}
        disabled={saving}
      />
    </label>
    <p class="muted" id={`${uid}-buy`}>
      {t("Puts it on the list once, even if you have enough.")}
    </p>
    {#if wrong || problem}
      <p class="problem" role="alert">{wrong || problem}</p>
    {/if}
    <footer>
      <button
        class="button ghost"
        type="button"
        disabled={saving}
        onclick={onclose}>{t("Cancel")}</button
      >
      <button
        class="button primary"
        type="submit"
        disabled={saving || Boolean(wrong)}
        >{#if saving}<LoaderCircle class="spin" size={16} />{/if}
        {t("Save")}</button
      >
    </footer>
  </form>
</Dialog>

<style>
  .stock-dialog {
    display: grid;
    width: min(30rem, calc(100vw - 2rem));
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
  p {
    margin: 0;
  }
  .muted {
    margin-top: -0.6rem;
  }
  .problem {
    color: var(--danger);
  }
  .numbers {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 1rem;
  }
</style>
