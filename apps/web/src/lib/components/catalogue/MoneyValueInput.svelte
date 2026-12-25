<script lang="ts">
  import { moneyFields, parseMoneyDraft } from "$lib/money";
  import { t } from "$lib/i18n";

  interface Props {
    label: string;
    value: string;
    allowEstimate?: boolean;
    /** Purchase price leaves its date to the Purchase date property. */
    offerDate?: boolean;
    disabled?: boolean;
    onChange?: (value: string) => void;
  }

  let {
    label,
    value = $bindable(),
    allowEstimate = true,
    offerDate = true,
    disabled = false,
    onChange,
  }: Props = $props();
  const fields = $derived(moneyFields(value));
  // Once a stored date is shown, keep its field while it is cleared or retyped.
  let keepDate = $state(false);
  $effect.pre(() => {
    if (fields.as_of) keepDate = true;
  });
  const error = $derived.by(() => {
    if (!value) return "";
    try {
      parseMoneyDraft(value, allowEstimate);
      return "";
    } catch (failure) {
      return failure instanceof Error
        ? failure.message
        : t("Check this value.");
    }
  });

  function update(key: string, text: string): void {
    const next = {
      ...fields,
      [key]: key === "currency" ? text.toUpperCase() : text,
    };
    change(
      JSON.stringify({
        amount: next.amount.trim(),
        currency: next.currency.trim(),
        basis: next.basis,
        ...(next.as_of ? { as_of: next.as_of } : {}),
        ...(next.notes ? { notes: next.notes } : {}),
      }),
    );
  }

  function change(next: string): void {
    value = next;
    onChange?.(next);
  }
</script>

<fieldset class="money-input" {disabled}>
  <legend>{label}</legend>
  <div class="amount-row">
    <label class="field">
      <span>{t("Amount")}</span>
      <input
        class="input"
        aria-label={t("{label} amount", { label })}
        inputmode="decimal"
        value={fields.amount}
        oninput={(event) => update("amount", event.currentTarget.value)}
        placeholder="249.99"
        maxlength="17"
      />
    </label>
    <label class="field">
      <span>{t("Currency")}</span>
      <input
        class="input"
        aria-label={t("{label} currency", { label })}
        value={fields.currency}
        oninput={(event) => update("currency", event.currentTarget.value)}
        placeholder="PLN"
        maxlength="3"
        autocapitalize="characters"
      />
    </label>
  </div>
  <label class="field">
    <span>{t("Source basis")}</span>
    <select
      class="select"
      aria-label={t("{label} source basis", { label })}
      value={fields.basis}
      onchange={(event) => update("basis", event.currentTarget.value)}
    >
      <option value="user_provided">{t("User-provided")}</option>
      <option value="evidence">{t("From evidence")}</option>
      {#if allowEstimate}<option value="estimate">{t("Estimate")}</option>{/if}
    </select>
  </label>
  {#if offerDate || keepDate || fields.as_of}
    <label class="field">
      <span>{t("Value date")} <small>{t("optional")}</small></span>
      <input
        class="input"
        type="date"
        aria-label={t("{label} value date", { label })}
        value={fields.as_of}
        oninput={(event) => update("as_of", event.currentTarget.value)}
      />
    </label>
  {/if}
  <label class="field">
    <span>{t("Notes")} <small>{t("optional")}</small></span>
    <textarea
      class="textarea"
      aria-label={t("{label} notes", { label })}
      value={fields.notes}
      oninput={(event) => update("notes", event.currentTarget.value)}
      maxlength="1000"
      rows="2"></textarea>
  </label>
  {#if error}<p class="validation" role="alert">{error}</p>{/if}
  <div class="money-help">
    <small
      >{t(
        "Use a decimal point. Estimates retain their label after review.",
      )}</small
    >
    {#if value}<button
        class="button ghost small"
        type="button"
        onclick={() => change("")}>{t("Clear {label}", { label })}</button
      >{/if}
  </div>
</fieldset>

<style>
  .money-input {
    display: grid;
    min-width: 0;
    gap: 0.75rem;
    margin: 0;
    padding: 0.85rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
  }
  legend {
    padding: 0 0.25rem;
    font-size: 0.85rem;
    font-weight: 700;
  }
  .amount-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(5rem, 0.45fr);
    gap: 0.65rem;
  }
  .money-help {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 0.5rem;
  }
  small {
    color: var(--muted);
  }
  .validation {
    margin: 0;
    color: var(--danger);
    font-size: 0.8rem;
  }
</style>
