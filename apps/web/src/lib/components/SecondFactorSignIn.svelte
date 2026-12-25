<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import { onMount } from "svelte";
  import { secondFactorExpired, secondFactorProblem } from "$lib/secondFactor";
  import { answerSecondFactor } from "$lib/stores/auth";
  import { t } from "$lib/i18n";

  interface Props {
    challenge: string;
    email: string;
    workspaceSlug: string;
    /** Back to the password, with the reason if there is one. */
    onrestart: (reason: string) => void;
  }

  const { challenge, email, workspaceSlug, onrestart }: Props = $props();

  let code = $state("");
  let recovery = $state(false);
  let busy = $state(false);
  let error = $state("");
  let input = $state<HTMLInputElement>();

  onMount(() => input?.focus());

  function switchKind(): void {
    recovery = !recovery;
    code = "";
    error = "";
    input?.focus();
  }

  async function submit(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (busy) return;
    busy = true;
    error = "";
    try {
      await answerSecondFactor(challenge, code.trim(), workspaceSlug);
    } catch (reason) {
      if (secondFactorExpired(reason)) {
        onrestart(t("That took too long. Enter your password again."));
        return;
      }
      error = secondFactorProblem(reason);
      code = "";
      input?.focus();
    } finally {
      busy = false;
    }
  }
</script>

<form onsubmit={submit}>
  <h2>{recovery ? t("Enter a recovery code") : t("Enter your code")}</h2>
  <p class="muted small-copy">
    {recovery
      ? t(
          "Use one of the codes you saved when you turned this on. It works once.",
        )
      : t("Open your authenticator app and enter the code for {email}.", {
          email,
        })}
  </p>
  <label class="field">
    <span>{recovery ? t("Recovery code") : t("Code from the app")}</span>
    <input
      class="input code"
      class:recovery
      bind:this={input}
      bind:value={code}
      name="one-time-code"
      type="text"
      inputmode={recovery ? "text" : "numeric"}
      autocomplete={recovery ? "off" : "one-time-code"}
      autocapitalize="none"
      spellcheck="false"
      maxlength={recovery ? 40 : 10}
      required
    />
  </label>
  {#if error}<p class="form-error" role="alert">{error}</p>{/if}
  <button class="button primary submit" type="submit" disabled={busy}>
    {#if busy}<LoaderCircle class="spin" size={17} />{/if}
    {t("Sign in")}
  </button>
  <div class="other-ways">
    <button class="text-button" type="button" onclick={switchKind}>
      {recovery ? t("Use the app instead") : t("Use a recovery code")}
    </button>
    <button class="text-button" type="button" onclick={() => onrestart("")}>
      {t("Start again")}
    </button>
  </div>
</form>

<style>
  form {
    display: grid;
    gap: 1rem;
  }
  h2,
  p {
    margin: 0;
  }
  .submit {
    width: 100%;
    margin-top: 0.2rem;
  }
  .code {
    font-variant-numeric: tabular-nums;
    letter-spacing: 0.18em;
  }
  .code.recovery {
    letter-spacing: 0.04em;
  }
  .other-ways {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    gap: 0.5rem 1rem;
  }
  .text-button {
    min-height: 2.75rem;
    padding: 0;
    border: 0;
    background: none;
    color: var(--accent-ink);
    font-size: 0.82rem;
    font-weight: 650;
    cursor: pointer;
  }
  .text-button:hover {
    text-decoration: underline;
  }
  @media (max-width: 560px) {
    .submit {
      min-height: 3rem;
      font-size: 1rem;
    }
  }
</style>
