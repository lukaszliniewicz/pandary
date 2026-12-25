<script lang="ts">
  import { goto } from "$app/navigation";
  import { resolve } from "$app/paths";
  import CircleHelp from "@lucide/svelte/icons/circle-help";
  import KeyRound from "@lucide/svelte/icons/key-round";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import { onMount } from "svelte";
  import { ApiError } from "$lib/api/client";
  import AuthFrame from "$lib/components/AuthFrame.svelte";
  import PasswordInput from "$lib/components/PasswordInput.svelte";
  import TurnstileCheck from "$lib/components/TurnstileCheck.svelte";
  import {
    signInVerification,
    verificationCode,
    type SignInVerification,
  } from "$lib/humanVerification";
  import {
    confirmPasswordReset,
    passwordResetAvailable,
    requestPasswordReset,
    resetLinkInvalid,
    tokenFromFragment,
  } from "$lib/passwordReset";
  import { withRetryTime } from "$lib/secondFactor";
  import { refreshAuth } from "$lib/stores/auth";
  import Rich from "$lib/components/Rich.svelte";
  import { rich, t } from "$lib/i18n";

  type Step = "loading" | "unavailable" | "ask" | "sent" | "choose" | "done";

  let step = $state<Step>("loading");
  let token = $state<string | null>(null);
  let email = $state("");
  let password = $state("");
  let busy = $state(false);
  let error = $state("");
  let verification = $state<SignInVerification | null>(null);
  let checkShown = $state(false);
  let checkRound = $state(0);
  let verificationToken = $state<string | null>(null);

  onMount(() => {
    void begin(window.location.hash);
  });

  // A link opened in the tab that asked for it changes only the fragment.
  function linkOpened(): void {
    if (tokenFromFragment(window.location.hash))
      void begin(window.location.hash);
  }

  async function begin(hash: string): Promise<void> {
    token = tokenFromFragment(hash);
    if (token) {
      // A link that works must not stay in the address bar or the history.
      window.history.replaceState(
        window.history.state,
        "",
        window.location.pathname,
      );
      error = "";
      step = "choose";
      return;
    }
    try {
      const [available, check] = await Promise.all([
        passwordResetAvailable(),
        signInVerification().catch(() => null),
      ]);
      verification = check;
      checkShown = Boolean(check?.provider && check.required);
      step = available ? "ask" : "unavailable";
    } catch {
      error = t("Pandary could not reach the server.");
      step = "ask";
    }
  }

  function problem(reason: unknown): string {
    return reason instanceof ApiError
      ? withRetryTime(reason.message, reason.retryAfter)
      : t("Pandary could not reach the server. Try again.");
  }

  async function ask(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (busy) return;
    if (checkShown && !verificationToken) {
      error = t("Finish the check below first.");
      return;
    }
    busy = true;
    error = "";
    const proof = verificationToken;
    try {
      await requestPasswordReset(email.trim(), proof);
      step = "sent";
    } catch (reason) {
      if (
        reason instanceof ApiError &&
        verificationCode(reason.detail) === "verification_required" &&
        verification?.provider
      )
        checkShown = true;
      else error = problem(reason);
    } finally {
      busy = false;
      if (proof) {
        // A check is good for one attempt.
        verificationToken = null;
        checkRound += 1;
      }
    }
  }

  async function choose(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (busy || !token) return;
    busy = true;
    error = "";
    try {
      await confirmPasswordReset(token, password);
      token = null;
      step = "done";
    } catch (reason) {
      if (resetLinkInvalid(reason)) {
        token = null;
        await begin("");
        error = t(
          "That link does not work any more. Links work once, for 30 minutes. Ask for a new one.",
        );
      } else error = problem(reason);
    } finally {
      busy = false;
      password = "";
    }
  }

  async function signIn(): Promise<void> {
    // Whoever was signed in here has been signed out by the new password.
    await refreshAuth();
    await goto(resolve("/login"));
  }
</script>

<svelte:window onhashchange={linkOpened} />

<AuthFrame>
  <section class="auth-card card" aria-labelledby="reset-title">
    <div class="auth-icon"><KeyRound size={21} /></div>

    {#if step === "loading"}
      <h2 id="reset-title">{t("Reset your password")}</h2>
      <LoaderCircle class="spin" size={20} aria-label={t("Loading")} />
    {:else if step === "unavailable"}
      <h2 id="reset-title">{t("Reset your password")}</h2>
      <p>
        {t(
          "This server cannot send email. Ask an administrator of your workspace to set a new password for you.",
        )}
      </p>
      <p class="muted small-copy">
        <Rich
          parts={rich(
            "If you run this server, use <code>sudo pandaryctl users reset-password</code>.",
          )}
        />
      </p>
    {:else if step === "ask"}
      <h2 id="reset-title">{t("Reset your password")}</h2>
      <p class="muted small-copy">
        {t("Pandary sends you a link for choosing a new one.")}
      </p>
      <form class="reset-form" onsubmit={ask}>
        <label class="field">
          <span>{t("Email")}</span>
          <input
            class="input"
            bind:value={email}
            name="email"
            type="email"
            autocomplete="username"
            autocapitalize="none"
            spellcheck="false"
            required
          />
        </label>
        {#if checkShown && verification?.turnstile_site_key}
          {#key checkRound}
            <TurnstileCheck
              siteKey={verification.turnstile_site_key}
              action={verification.turnstile_action}
              ontoken={(value) => (verificationToken = value)}
            />
          {/key}
        {/if}
        {#if error}<p class="form-error" role="alert">{error}</p>{/if}
        <button
          class="button primary auth-submit"
          type="submit"
          disabled={busy}
        >
          {#if busy}<LoaderCircle class="spin" size={17} />{/if}
          {t("Send the link")}
        </button>
      </form>
    {:else if step === "sent"}
      <h2 id="reset-title">{t("Look in your mail")}</h2>
      <p role="status">
        {t(
          "If {email} has an account here, a link is on its way. It works once, for 30 minutes.",
          { email: email.trim() },
        )}
      </p>
      <p class="muted small-copy">
        {t(
          "Nothing after a few minutes? Look in the spam folder and check the address.",
        )}
      </p>
      <button
        class="button auth-submit"
        type="button"
        onclick={() => (step = "ask")}>{t("Try another address")}</button
      >
    {:else if step === "choose"}
      <h2 id="reset-title">{t("Choose a new password")}</h2>
      <p class="muted small-copy">
        {t(
          "You will be signed out on every device. App passwords stop working too.",
        )}
      </p>
      <form class="reset-form" onsubmit={choose}>
        <PasswordInput
          bind:value={password}
          inputId="reset-new-password"
          label={t("New password")}
          autocomplete="new-password"
          minlength={10}
          required
          help={t("At least 10 characters.")}
        />
        {#if error}<p class="form-error" role="alert">{error}</p>{/if}
        <button
          class="button primary auth-submit"
          type="submit"
          disabled={busy}
        >
          {#if busy}<LoaderCircle class="spin" size={17} />{/if}
          {t("Save the new password")}
        </button>
      </form>
    {:else}
      <h2 id="reset-title">{t("Your password is changed")}</h2>
      <p role="status">
        {t("Sign in with it. You were signed out everywhere else.")}
      </p>
      <button class="button primary auth-submit" type="button" onclick={signIn}
        >{t("Sign in")}</button
      >
    {/if}

    {#if step !== "done" && step !== "choose"}
      <a class="auth-help" href={resolve("/login")}>{t("Back to sign in")}</a>
    {:else if step === "choose"}
      <a class="auth-help" href={resolve("/help")}
        ><CircleHelp size={15} /> {t("Connection and server help")}</a
      >
    {/if}
  </section>
</AuthFrame>

<style>
  .reset-form {
    display: grid;
    gap: 1rem;
  }
</style>
