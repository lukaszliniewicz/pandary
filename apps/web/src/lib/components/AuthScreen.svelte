<script lang="ts">
  import { resolve } from "$app/paths";
  import CircleHelp from "@lucide/svelte/icons/circle-help";
  import KeyRound from "@lucide/svelte/icons/key-round";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import { onMount } from "svelte";
  import { ApiError } from "$lib/api/client";
  import AuthFrame from "$lib/components/AuthFrame.svelte";
  import TurnstileCheck from "$lib/components/TurnstileCheck.svelte";
  import PasswordInput from "$lib/components/PasswordInput.svelte";
  import SecondFactorSignIn from "$lib/components/SecondFactorSignIn.svelte";
  import {
    signInVerification,
    verificationCode,
    type SignInVerification,
  } from "$lib/humanVerification";
  import { secondFactorChallenge, withRetryTime } from "$lib/secondFactor";
  import {
    bootstrap,
    login,
    refreshAuth,
    type BootstrapCapabilityState,
  } from "$lib/stores/auth";
  import Rich from "$lib/components/Rich.svelte";
  import { locale, rich, t } from "$lib/i18n";

  interface Props {
    mode: "login" | "setup";
    bootstrapTokenRequired?: boolean;
    bootstrapAvailable?: boolean;
    bootstrapState?: BootstrapCapabilityState;
    bootstrapExpiresAt?: string | null;
    canonicalOrigin?: string | null;
  }

  const {
    mode,
    bootstrapTokenRequired = false,
    bootstrapAvailable = false,
    bootstrapState = "unavailable",
    bootstrapExpiresAt = null,
    canonicalOrigin = null,
  }: Props = $props();
  let email = $state("");
  let password = $state("");
  let workspaceSlug = $state("");
  let displayName = $state("");
  let workspaceName = $state("My things");
  let bootstrapToken = $state("");
  let busy = $state(false);
  let refreshing = $state(false);
  let error = $state("");
  // Human verification is shown only when the server asks for it.
  let verification = $state<SignInVerification | null>(null);
  let checkShown = $state(false);
  let checkRound = $state(0);
  let verificationToken = $state<string | null>(null);
  let submitWhenVerified = $state(false);
  let form = $state<HTMLFormElement>();
  // Set once the password was right and the account also asks for a code.
  let challenge = $state<string | null>(null);
  const awaitingCheck = $derived(submitWhenVerified && !verificationToken);

  const setupAvailable = $derived(
    mode === "setup" && bootstrapState === "available" && bootstrapAvailable,
  );
  const setupNotice = $derived(blockedSetupNotice(bootstrapState));

  $effect(() => {
    if (!setupAvailable || !bootstrapTokenRequired) bootstrapToken = "";
  });

  function blockedSetupNotice(state: BootstrapCapabilityState): {
    title: string;
    copy: string;
    recovery?: ReturnType<typeof rich>;
  } {
    switch (state) {
      case "expired":
        return {
          title: t("The setup code expired"),
          copy: t("This server's first-owner setup window has ended."),
          recovery: rich(
            "Ask a local admin to run <code>sudo pandaryctl bootstrap-reissue</code> on the server, then check again.",
          ),
        };
      case "revoked":
        return {
          title: t("The setup code was revoked"),
          copy: t(
            "This server no longer accepts its previous first-owner setup code.",
          ),
          recovery: rich(
            "Ask a local admin to run <code>sudo pandaryctl bootstrap-reissue</code> on the server, then check again.",
          ),
        };
      case "consumed":
        return {
          title: t("The setup code was already used"),
          copy: t(
            "This is unusual. If another owner completed setup, Pandary will take you to sign in.",
          ),
          recovery: rich(
            "If the server still has no owner, ask a local admin to run <code>sudo pandaryctl bootstrap-reissue</code>, then check again.",
          ),
        };
      case "bootstrapped":
        return {
          title: t("Pandary is already set up"),
          copy: t("Sign in with an existing account on this server."),
        };
      default:
        return {
          title: t("Server setup needs repair"),
          copy: t(
            "Pandary cannot confirm a usable first-owner setup capability for this server.",
          ),
          recovery: rich(
            "Ask a local admin to run <code>sudo pandaryctl repair</code> and inspect its diagnostics, then check again.",
          ),
        };
    }
  }

  onMount(() => {
    if (mode !== "login") return;
    signInVerification()
      .then((current) => {
        verification = current;
        checkShown = current.provider !== null && current.required;
      })
      .catch(() => {
        // The server will still ask for a check if it needs one.
      });
  });

  function receiveToken(token: string | null): void {
    verificationToken = token;
    if (token && submitWhenVerified && !busy) {
      submitWhenVerified = false;
      form?.requestSubmit();
    }
  }

  async function askForVerification(reason: ApiError): Promise<void> {
    const provider =
      (reason.detail as { detail?: { provider?: unknown } }).detail?.provider ??
      null;
    if (verification?.provider !== provider) {
      try {
        verification = await signInVerification();
      } catch {
        verification = null;
      }
    }
    if (!verification?.provider) {
      error = reason.message;
      return;
    }
    checkShown = true;
  }

  function formatExpiry(value: string): string {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return new Intl.DateTimeFormat(locale(), {
      dateStyle: "medium",
      timeStyle: "short",
    }).format(date);
  }

  async function checkAgain(): Promise<void> {
    refreshing = true;
    error = "";
    try {
      await refreshAuth();
    } catch {
      error = t("Pandary could not refresh this server's setup status.");
    } finally {
      refreshing = false;
    }
  }

  function restart(reason: string): void {
    challenge = null;
    error = reason;
  }

  async function submit(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    busy = true;
    error = "";
    try {
      if (mode === "setup") {
        const submittedBootstrapToken = bootstrapTokenRequired
          ? bootstrapToken
          : "";
        bootstrapToken = "";
        await bootstrap({
          email,
          password,
          displayName,
          workspaceName,
          bootstrapToken: submittedBootstrapToken,
        });
      } else {
        const token = verificationToken;
        if (checkShown && !token) {
          // Sign in as soon as the check below has finished.
          submitWhenVerified = true;
          return;
        }
        try {
          await login(email, password, workspaceSlug, token);
        } finally {
          if (token) {
            // A token buys one attempt. Start a fresh check for the next.
            verificationToken = null;
            checkRound += 1;
          }
        }
      }
    } catch (reason) {
      if (reason instanceof ApiError) {
        const code = verificationCode(reason.detail);
        const next = secondFactorChallenge(reason);
        if (next) {
          challenge = next;
          password = "";
        } else if (code === "verification_required") {
          submitWhenVerified = true;
          await askForVerification(reason);
        } else if (code === "verification_failed") {
          await askForVerification(reason);
          error = reason.message;
        } else if (reason.status === 401 && mode === "login") {
          error = t("That email and password do not match an account here.");
        } else {
          error = withRetryTime(reason.message, reason.retryAfter);
        }
      } else {
        error = t("Pandary could not reach the server.");
      }
    } finally {
      busy = false;
    }
  }
</script>

<AuthFrame>
  {#if mode === "setup" && !setupAvailable}
    <section class="auth-card card" aria-labelledby="setup-state-title">
      <div class="auth-icon"><KeyRound size={21} /></div>
      <h2 id="setup-state-title">{setupNotice.title}</h2>
      <p class="muted small-copy">{setupNotice.copy}</p>
      {#if setupNotice.recovery}
        <p class="setup-recovery">
          <Rich parts={setupNotice.recovery} />
        </p>
      {/if}
      {#if error}<p class="form-error" role="alert">{error}</p>{/if}
      <button
        class="button secondary auth-submit"
        type="button"
        onclick={checkAgain}
        disabled={refreshing}
      >
        {#if refreshing}<LoaderCircle class="spin" size={17} />{/if}
        {t("Check again")}
      </button>
      <a class="auth-help" href={resolve("/help")}
        ><CircleHelp size={15} /> {t("Connection and server help")}</a
      >
    </section>
  {:else if challenge}
    <section class="auth-card card">
      <div class="auth-icon"><KeyRound size={21} /></div>
      <SecondFactorSignIn
        {challenge}
        {email}
        {workspaceSlug}
        onrestart={restart}
      />
    </section>
  {:else}
    <form class="auth-card card" onsubmit={submit} bind:this={form}>
      <div class="auth-icon"><KeyRound size={21} /></div>
      <h2>
        {mode === "setup"
          ? t("Create your private catalogue")
          : t("Sign in to Pandary")}
      </h2>
      <p class="muted small-copy">
        {mode === "setup"
          ? t("This creates the first owner and workspace on this server.")
          : t("Use the account attached to this Pandary server.")}
      </p>

      {#if mode === "setup"}
        {#if bootstrapTokenRequired}
          <PasswordInput
            bind:value={bootstrapToken}
            inputId="server-setup-code"
            label={t("Server setup code")}
            name="bootstrap-token"
            autocomplete="one-time-code"
            required
            help={t(
              "Read it locally from the root-only onboarding receipt. It is never shown in public Help.",
            )}
          />
        {:else}
          <p class="field-help local-setup-copy">
            {t(
              "This server selected local setup without a code. That is a server setting, not a browser bypass.",
            )}
          </p>
        {/if}
        {#if canonicalOrigin || bootstrapExpiresAt}
          <dl class="setup-details" aria-label={t("Server setup details")}>
            {#if canonicalOrigin}
              <div>
                <dt>{t("Server")}</dt>
                <dd><code>{canonicalOrigin}</code></dd>
              </div>
            {/if}
            {#if bootstrapExpiresAt}
              <div>
                <dt>{t("Setup window ends")}</dt>
                <dd>
                  <time datetime={bootstrapExpiresAt}
                    >{formatExpiry(bootstrapExpiresAt)}</time
                  >
                </dd>
              </div>
            {/if}
          </dl>
        {/if}
        <label class="field">
          <span>{t("Your name")} <small>{t("optional")}</small></span>
          <input
            class="input"
            bind:value={displayName}
            name="display-name"
            autocomplete="name"
            placeholder={t("Pat")}
          />
        </label>
        <label class="field">
          <span>{t("Catalogue name")}</span>
          <input
            class="input"
            bind:value={workspaceName}
            name="workspace-name"
            required
            maxlength="160"
          />
        </label>
      {/if}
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
      <PasswordInput
        bind:value={password}
        inputId="account-password"
        label={t("Password")}
        name="password"
        autocomplete={mode === "setup" ? "new-password" : "current-password"}
        minlength={mode === "setup" ? 10 : 1}
        required
        help={mode === "setup" ? t("At least 10 characters.") : undefined}
      />
      {#if mode === "login"}
        <a class="auth-forgot" href={resolve("/reset-password")}
          >{t("Forgot your password?")}</a
        >
        <details class="auth-advanced">
          <summary>{t("Choose a workspace")}</summary>
          <label class="field">
            <span>{t("Workspace slug")} <small>{t("optional")}</small></span>
            <input
              class="input"
              bind:value={workspaceSlug}
              name="workspace-slug"
              autocomplete="off"
              autocapitalize="none"
              spellcheck="false"
              placeholder={t("Leave blank for your first workspace")}
            />
            <small class="field-help"
              >{t(
                "Use this only when your account belongs to more than one workspace.",
              )}</small
            >
          </label>
        </details>
      {/if}

      {#if mode === "login" && checkShown}
        <!-- One component per provider; Turnstile is the only one today. -->
        {#key checkRound}
          {#if verification?.provider === "turnstile" && verification.turnstile_site_key}
            <TurnstileCheck
              siteKey={verification.turnstile_site_key}
              action={verification.turnstile_action}
              ontoken={receiveToken}
            />
          {/if}
        {/key}
      {/if}

      {#if error}<p class="form-error" role="alert">{error}</p>{/if}
      <button class="button primary auth-submit" type="submit" disabled={busy}>
        {#if busy || awaitingCheck}<LoaderCircle class="spin" size={17} />{/if}
        {#if mode === "setup"}
          {t("Create Pandary")}
        {:else if awaitingCheck}
          {t("Signing in after the check")}
        {:else}
          {t("Sign in")}
        {/if}
      </button>

      {#if mode === "login"}
        <p class="auth-switch">
          {t(
            "One server can host many accounts and workspaces. These credentials identify only yours.",
          )}
        </p>
      {/if}
      <a class="auth-help" href={resolve("/help")}
        ><CircleHelp size={15} /> {t("Connection and server help")}</a
      >
    </form>
  {/if}
</AuthFrame>

<style>
  .field-help {
    color: var(--muted);
    font-size: 0.72rem;
    text-align: center;
  }
  .local-setup-copy {
    margin: 0;
  }
  .setup-details {
    display: grid;
    gap: 0.45rem;
    margin: 0;
    padding: 0.8rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    background: var(--paper);
    color: var(--muted);
    font-size: 0.75rem;
  }
  .setup-details div {
    display: grid;
    grid-template-columns: minmax(7.5rem, auto) minmax(0, 1fr);
    gap: 0.7rem;
  }
  .setup-details dt {
    font-weight: 650;
  }
  .setup-details dd {
    min-width: 0;
    margin: 0;
    overflow-wrap: anywhere;
    text-align: right;
  }
  .setup-recovery {
    margin: 0;
    padding: 0.8rem;
    border-left: 3px solid var(--accent);
    background: var(--accent-wash);
    color: var(--ink);
    font-size: 0.82rem;
    line-height: 1.45;
  }
  .auth-forgot {
    width: fit-content;
    margin-top: -0.4rem;
    color: var(--accent-ink);
    font-size: 0.8rem;
    font-weight: 650;
  }
  .auth-advanced {
    border-top: 1px solid var(--line);
    padding-top: 0.7rem;
  }
  .auth-advanced summary {
    width: fit-content;
    cursor: pointer;
    color: var(--muted);
    font-size: 0.75rem;
    font-weight: 650;
  }
  .auth-advanced[open] summary {
    margin-bottom: 0.8rem;
  }
  .field > span small {
    font-weight: 500;
  }
</style>
