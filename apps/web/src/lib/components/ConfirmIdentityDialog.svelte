<!--
  Asks for the password, and for a code when the account uses one, before
  something that only its owner may do. The dialog stays open until `action`
  succeeds.
-->
<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import { tick, type Snippet } from "svelte";
  import Dialog from "$lib/components/Dialog.svelte";
  import PasswordInput from "$lib/components/PasswordInput.svelte";
  import {
    secondFactorCodeMissing,
    secondFactorProblem,
    type IdentityProof,
  } from "$lib/secondFactor";
  import { t } from "$lib/i18n";

  interface Props {
    title: string;
    confirm: string;
    danger?: boolean;
    /** Text the person has to type, for something that cannot be undone. */
    typed?: { label: string; expected: string };
    action: (proof: IdentityProof) => Promise<void>;
    onclose: () => void;
    children: Snippet;
  }

  const {
    title,
    confirm,
    danger = false,
    typed,
    action,
    onclose,
    children,
  }: Props = $props();

  let password = $state("");
  let code = $state("");
  let typedText = $state("");
  let codeAsked = $state(false);
  let busy = $state(false);
  let error = $state("");
  let codeInput = $state<HTMLInputElement>();

  const matches = $derived(
    !typed ||
      typedText.trim().toLowerCase() === typed.expected.trim().toLowerCase(),
  );

  async function submit(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (busy || !matches) return;
    busy = true;
    error = "";
    try {
      await action({
        current_password: password,
        ...(codeAsked ? { code: code.trim() } : {}),
      });
    } catch (reason) {
      if (secondFactorCodeMissing(reason) && !codeAsked) codeAsked = true;
      else error = secondFactorProblem(reason);
      code = "";
    } finally {
      busy = false;
    }
    if (codeAsked && !error) {
      await tick();
      codeInput?.focus();
    }
  }
</script>

<Dialog
  labelledby="confirm-identity-title"
  closeOnBackdrop={false}
  {busy}
  {onclose}
>
  <form class="card confirm-identity" onsubmit={submit}>
    <h2 id="confirm-identity-title">{title}</h2>
    {@render children()}
    {#if typed}
      <label class="field">
        <span>{typed.label}</span>
        <input
          class="input"
          bind:value={typedText}
          autocomplete="off"
          autocapitalize="none"
          spellcheck="false"
          required
        />
      </label>
    {/if}
    <PasswordInput
      bind:value={password}
      inputId="confirm-identity-password"
      label={t("Your password")}
      autocomplete="current-password"
      required
    />
    {#if codeAsked}
      <label class="field">
        <span>{t("Code from your authenticator app, or a recovery code")}</span>
        <input
          class="input"
          bind:this={codeInput}
          bind:value={code}
          autocomplete="one-time-code"
          autocapitalize="none"
          spellcheck="false"
          maxlength="40"
          required
        />
      </label>
    {/if}
    {#if error}<p class="form-error" role="alert">{error}</p>{/if}
    <footer>
      <button
        class="button ghost"
        type="button"
        disabled={busy}
        onclick={onclose}>{t("Cancel")}</button
      >
      <button
        class="button"
        class:primary={!danger}
        class:danger
        type="submit"
        disabled={busy || !matches}
      >
        {#if busy}<LoaderCircle class="spin" size={16} />{/if}
        {confirm}
      </button>
    </footer>
  </form>
</Dialog>

<style>
  .confirm-identity {
    display: grid;
    width: min(100%, 31rem);
    max-height: calc(100dvh - 2.4rem);
    gap: 1rem;
    padding: 1.25rem;
    overflow: auto;
  }
  h2 {
    margin: 0;
  }
  .confirm-identity :global(p) {
    margin: 0;
    line-height: 1.5;
  }
  footer {
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 0.6rem;
  }
</style>
