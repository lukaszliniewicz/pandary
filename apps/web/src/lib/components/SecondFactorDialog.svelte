<script lang="ts">
  import Copy from "@lucide/svelte/icons/copy";
  import Download from "@lucide/svelte/icons/download";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import { tick } from "svelte";
  import Dialog from "$lib/components/Dialog.svelte";
  import PasswordInput from "$lib/components/PasswordInput.svelte";
  import QrCode from "$lib/components/QrCode.svelte";
  import {
    confirmSecondFactor,
    groupedKey,
    recoveryCodesFile,
    replaceRecoveryCodes,
    secondFactorProblem,
    startSecondFactor,
    turnOffSecondFactor,
    type SecondFactorSetup,
  } from "$lib/secondFactor";
  import { notify } from "$lib/stores/toasts";
  import Rich from "$lib/components/Rich.svelte";
  import { rich, t } from "$lib/i18n";

  interface Props {
    /** Turn it on, make new recovery codes, or turn it off. */
    task: "on" | "codes" | "off";
    account: string;
    onclose: () => void;
  }

  const { task, account, onclose }: Props = $props();

  let password = $state("");
  let code = $state("");
  let setup = $state<SecondFactorSetup | null>(null);
  let codes = $state<string[] | null>(null);
  let busy = $state(false);
  let error = $state("");
  let panel = $state<HTMLElement>();

  const title = $derived(
    codes
      ? t("Save your recovery codes")
      : setup
        ? t("Add Pandary to your app")
        : {
            on: t("Turn on codes at sign-in"),
            codes: t("Make new recovery codes"),
            off: t("Turn off codes at sign-in"),
          }[task],
  );

  function close(): void {
    // The codes are shown once, so closing them is a decision of its own.
    if (codes) {
      error = t(
        "These codes are not shown again. Save them, then choose Done.",
      );
      return;
    }
    onclose();
  }

  async function focusNext(): Promise<void> {
    await tick();
    panel?.querySelector<HTMLElement>("[data-step-focus]")?.focus();
  }

  async function submit(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (busy) return;
    busy = true;
    error = "";
    try {
      if (setup) {
        codes = await confirmSecondFactor(code.trim());
      } else if (task === "on") {
        setup = await startSecondFactor(password);
      } else if (task === "codes") {
        codes = await replaceRecoveryCodes(password, code.trim());
      } else {
        await turnOffSecondFactor(password, code.trim());
        notify(t("Signing in no longer asks for a code."), "positive");
        onclose();
        return;
      }
      password = "";
      code = "";
    } catch (reason) {
      error = secondFactorProblem(reason);
      code = "";
    } finally {
      busy = false;
    }
    if (!error) await focusNext();
  }

  async function copy(text: string, copied: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(text);
      notify(copied, "positive");
    } catch {
      error = t("The browser did not allow copying. Select the text instead.");
    }
  }

  function download(values: string[]): void {
    const url = URL.createObjectURL(
      new Blob([recoveryCodesFile(account, values)], { type: "text/plain" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = "pandary-recovery-codes.txt";
    link.click();
    URL.revokeObjectURL(url);
  }
</script>

{#snippet codeField(label: string)}
  <label class="field">
    <span>{label}</span>
    <input
      class="input"
      bind:value={code}
      name="one-time-code"
      type="text"
      inputmode={setup ? "numeric" : "text"}
      autocomplete="one-time-code"
      autocapitalize="none"
      spellcheck="false"
      maxlength="40"
      required
    />
  </label>
{/snippet}

<Dialog
  labelledby="second-factor-title"
  closeOnBackdrop={false}
  {busy}
  onclose={close}
>
  <div class="card panel" bind:this={panel}>
    <header>
      <h2 id="second-factor-title">{title}</h2>
      {#if !codes}
        <button
          class="icon-button"
          type="button"
          aria-label={t("Close")}
          disabled={busy}
          onclick={onclose}><X size={18} /></button
        >
      {/if}
    </header>

    {#if codes}
      <p>
        {t(
          "Each code works once, in place of a code from the app. Keep them somewhere other than your phone: without the phone and these codes, only the server's operator can let you back in.",
        )}
      </p>
      <ul class="codes" aria-label={t("Recovery codes")}>
        {#each codes as item (item)}<li><code>{item}</code></li>{/each}
      </ul>
      {#if error}<p class="form-error" role="alert">{error}</p>{/if}
      <footer>
        <button
          class="button ghost"
          type="button"
          onclick={() =>
            void copy((codes ?? []).join("\n"), t("Codes copied."))}
          ><Copy size={16} /> {t("Copy")}</button
        >
        <button
          class="button ghost"
          type="button"
          data-step-focus
          onclick={() => download(codes ?? [])}
          ><Download size={16} /> {t("Download")}</button
        >
        <button class="button primary" type="button" onclick={onclose}
          >{t("Done")}</button
        >
      </footer>
    {:else}
      <form onsubmit={submit}>
        {#if setup}
          <div class="scan">
            <div class="qr">
              <QrCode
                value={setup.otpauth_uri}
                label={t("QR code for an authenticator app")}
              />
            </div>
            <div class="scan-copy">
              <p>
                {t(
                  "Scan this with an authenticator app, for example Aegis, 2FAS, Google Authenticator or your password manager.",
                )}
              </p>
              <p>
                <Rich
                  parts={rich(
                    "Using the app on this device? <link>Open it here</link>, or enter this key by hand:",
                  )}
                  >{#snippet link(text)}<a
                      href={setup?.otpauth_uri}
                      rel="external">{text}</a
                    >{/snippet}</Rich
                >
              </p>
              <div class="key">
                <code>{groupedKey(setup.secret)}</code>
                <button
                  class="icon-button"
                  type="button"
                  aria-label={t("Copy the key")}
                  onclick={() =>
                    void copy(setup?.secret ?? "", t("Key copied."))}
                  ><Copy size={16} /></button
                >
              </div>
            </div>
          </div>
          <label class="field">
            <span>{t("Code that the app shows now")}</span>
            <input
              class="input"
              data-step-focus
              bind:value={code}
              name="one-time-code"
              type="text"
              inputmode="numeric"
              autocomplete="one-time-code"
              maxlength="10"
              required
            />
          </label>
        {:else}
          {#if task === "on"}
            <p>
              {t(
                "After your password, Pandary will ask for a six-digit code from an app on your phone. Somebody who learns your password then still cannot sign in.",
              )}
            </p>
          {:else if task === "codes"}
            <p>{t("The codes you have now stop working.")}</p>
          {:else}
            <p>
              {t(
                "Your password alone will be enough to sign in, and your recovery codes stop working.",
              )}
            </p>
          {/if}
          <PasswordInput
            bind:value={password}
            inputId="second-factor-password"
            label={t("Current password")}
            autocomplete="current-password"
            required
          />
          {#if task !== "on"}
            {@render codeField(t("Code from the app, or a recovery code"))}
          {/if}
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
            class:primary={task !== "off"}
            class:danger={task === "off"}
            type="submit"
            disabled={busy}
          >
            {#if busy}<LoaderCircle class="spin" size={16} />{/if}
            {#if setup}
              {t("Turn on")}
            {:else}
              {{
                on: t("Continue"),
                codes: t("Make new codes"),
                off: t("Turn off"),
              }[task]}
            {/if}
          </button>
        </footer>
      </form>
    {/if}
  </div>
</Dialog>

<style>
  .panel {
    display: grid;
    width: min(100%, 34rem);
    max-height: calc(100dvh - 2.4rem);
    gap: 1rem;
    padding: 1.25rem;
    overflow: auto;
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
    flex-wrap: wrap;
    justify-content: flex-end;
  }
  h2,
  p {
    margin: 0;
  }
  p {
    line-height: 1.5;
  }
  form {
    display: grid;
    gap: 1rem;
  }
  .scan {
    display: grid;
    grid-template-columns: minmax(9rem, 13rem) minmax(0, 1fr);
    align-items: center;
    gap: 1.1rem;
  }
  .qr {
    border: 1px solid var(--line);
    border-radius: 0.7rem;
    background: white;
  }
  .scan-copy {
    display: grid;
    gap: 0.8rem;
    font-size: 0.88rem;
  }
  .scan-copy a {
    color: var(--accent-ink);
    font-weight: 650;
  }
  .key {
    display: flex;
    align-items: center;
    gap: 0.4rem;
  }
  .key code {
    overflow-wrap: anywhere;
  }
  .codes {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.5rem 1.2rem;
    margin: 0;
    padding: 0.9rem 1rem;
    border: 1px solid var(--line);
    border-radius: 0.7rem;
    background: var(--paper);
    list-style: none;
  }
  .codes code {
    font-size: 0.82rem;
    white-space: nowrap;
  }
  @media (max-width: 560px) {
    .scan,
    .codes {
      grid-template-columns: minmax(0, 1fr);
    }
    .qr {
      width: min(100%, 15rem);
      justify-self: center;
    }
    footer .button {
      flex: 1 1 auto;
    }
  }
</style>
