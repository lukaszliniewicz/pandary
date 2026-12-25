<script lang="ts">
  import ShieldCheck from "@lucide/svelte/icons/shield-check";
  import { onMount } from "svelte";
  import SecondFactorDialog from "$lib/components/SecondFactorDialog.svelte";
  import {
    secondFactorStatus,
    type SecondFactorStatus,
  } from "$lib/secondFactor";
  import { locale, t } from "$lib/i18n";

  interface Props {
    account: string;
    disabled?: boolean;
  }

  const { account, disabled = false }: Props = $props();

  let status = $state<SecondFactorStatus | null>(null);
  let failed = $state(false);
  let task = $state<"on" | "codes" | "off" | null>(null);

  onMount(load);

  async function load(): Promise<void> {
    failed = false;
    try {
      status = await secondFactorStatus();
    } catch {
      failed = true;
    }
  }

  function closeDialog(): void {
    task = null;
    void load();
  }

  function since(value: string | null): string {
    if (!value) return t("On.");
    const day = new Date(value).toLocaleDateString(locale(), {
      dateStyle: "long",
    });
    return t("On since {day}.", { day });
  }

  function codesLeft(count: number): string {
    if (count === 0) return t("No recovery codes are left.");
    return t(
      "{count, plural, one {# recovery code is left.} other {# recovery codes are left.}}",
      { count },
    );
  }
</script>

<section class="card factor-card" aria-labelledby="second-factor-card-title">
  <div class="heading">
    <span class="icon"><ShieldCheck size={20} /></span>
    <div>
      <h2 id="second-factor-card-title">{t("Codes at sign-in")}</h2>
      <p class="muted small-copy">
        {t("A code from an app on your phone, asked for after your password.")}
      </p>
    </div>
  </div>

  {#if failed}
    <p class="small-copy" role="status">
      {t("Pandary could not check whether this is on.")}
      <button class="button small ghost" type="button" onclick={load}
        >{t("Try again")}</button
      >
    </p>
  {:else if status?.enabled}
    <p>
      {since(status.confirmed_at)}
      <span class:few={status.recovery_codes_left < 3}
        >{codesLeft(status.recovery_codes_left)}</span
      >
    </p>
    <p class="muted small-copy">
      {t(
        "Browsers, phones and app passwords that were already connected keep working without a code. You can revoke them in the other two tabs.",
      )}
    </p>
    <div class="actions">
      <button
        class="button secondary"
        type="button"
        {disabled}
        onclick={() => (task = "codes")}>{t("New recovery codes")}</button
      >
      <button
        class="button secondary"
        type="button"
        {disabled}
        onclick={() => (task = "off")}>{t("Turn off")}</button
      >
    </div>
  {:else}
    <div class="actions">
      <button
        class="button secondary"
        type="button"
        disabled={disabled || status === null}
        onclick={() => (task = "on")}>{t("Turn on")}</button
      >
    </div>
  {/if}
</section>

{#if task}
  <SecondFactorDialog {task} {account} onclose={closeDialog} />
{/if}

<style>
  .factor-card {
    display: grid;
    align-content: start;
    gap: 0.9rem;
    padding: 1.15rem;
  }
  .heading {
    display: flex;
    align-items: center;
    gap: 0.75rem;
  }
  h2,
  p {
    margin: 0;
  }
  .icon {
    display: grid;
    flex: 0 0 2.6rem;
    width: 2.6rem;
    height: 2.6rem;
    place-items: center;
    border-radius: 0.75rem;
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .actions {
    display: flex;
    flex-wrap: wrap;
    gap: 0.6rem;
  }
  .few {
    color: var(--danger);
    font-weight: 650;
  }
</style>
