<script lang="ts">
  import ScanDialog from "$lib/components/ScanDialog.svelte";
  import type { Scan } from "$lib/scan";
  import ScanLine from "@lucide/svelte/icons/scan-line";
  import { t } from "$lib/i18n";

  interface Props {
    id: string;
    label: string;
    optional?: boolean;
    disabled?: boolean;
    value: string;
  }

  let {
    id,
    label,
    optional = false,
    disabled = false,
    value = $bindable(),
  }: Props = $props();

  let input = $state<HTMLInputElement>();
  let scanning = $state(false);

  async function scanned(scan: Scan): Promise<string | (() => void)> {
    if (scan.kind === "label")
      return t(
        "That is a Pandary label. The book's barcode is usually on its back cover.",
      );
    if (scan.kind === "other") return t("That is not a book's barcode.");
    return () => {
      value = scan.digits;
      scanning = false;
    };
  }
</script>

<div class="field">
  <label class="field-label" for={id}
    >{label}
    {#if optional}<small>{t("optional")}</small>{/if}</label
  >
  <div class="isbn-field">
    <input
      class="input"
      {id}
      bind:this={input}
      bind:value
      {disabled}
      inputmode="numeric"
      placeholder="978…"
    />
    <button
      class="button"
      type="button"
      {disabled}
      onclick={() => (scanning = true)}
      ><ScanLine size={16} /> {t("Scan")}</button
    >
  </div>
</div>

{#if scanning}
  <ScanDialog
    title={t("Scan a book")}
    hint={t("Point the camera at the barcode on the back cover.")}
    returnFocus={input ?? null}
    onclose={() => (scanning = false)}
    onscan={scanned}
  />
{/if}

<style>
  .isbn-field {
    display: flex;
    gap: 0.4rem;
  }
  .isbn-field .input {
    flex: 1;
    min-width: 7rem;
  }
</style>
