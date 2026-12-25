<script lang="ts">
  import KeyRound from "@lucide/svelte/icons/key-round";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import LogOut from "@lucide/svelte/icons/log-out";
  import { ApiError } from "$lib/api/client";
  import PasswordInput from "$lib/components/PasswordInput.svelte";
  import { authState, changePassword, logout } from "$lib/stores/auth";
  import { t } from "$lib/i18n";

  let currentPassword = $state("");
  let newPassword = $state("");
  let confirmation = $state("");
  let busy = $state(false);
  let error = $state("");

  async function submit(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    error = "";
    if (newPassword !== confirmation) {
      error = t("The new passwords do not match.");
      return;
    }
    busy = true;
    try {
      await changePassword(currentPassword, newPassword);
    } catch (reason) {
      error =
        reason instanceof ApiError
          ? reason.message
          : t("The password could not be changed.");
    } finally {
      busy = false;
    }
  }

  async function signOut(): Promise<void> {
    busy = true;
    error = "";
    try {
      await logout();
    } catch (reason) {
      error =
        reason instanceof Error
          ? reason.message
          : t("The session could not be closed.");
      busy = false;
    }
  }
</script>

<main class="password-canvas">
  <form class="password-card card" onsubmit={submit}>
    <span class="password-icon"><KeyRound size={22} /></span>
    <p class="eyebrow">{t("Account protection")}</p>
    <h1>{t("Choose your own password.")}</h1>
    <p class="muted">
      {t(
        "An administrator created or reset this account with a temporary password. Change it before opening the catalogue.",
      )}
    </p>

    {#if $authState.status === "authenticated"}
      <p class="account-line">
        <strong
          >{$authState.session.account.display_name ||
            t("Pandary user")}</strong
        >
        <span>{$authState.session.account.email}</span>
      </p>
    {/if}

    <PasswordInput
      bind:value={currentPassword}
      inputId="temporary-password"
      label={t("Temporary password")}
      autocomplete="current-password"
      required
    />
    <PasswordInput
      bind:value={newPassword}
      inputId="replacement-password"
      label={t("New password")}
      autocomplete="new-password"
      minlength={10}
      required
      help={t(
        "At least 10 characters and different from the temporary password.",
      )}
    />
    <PasswordInput
      bind:value={confirmation}
      inputId="replacement-password-confirmation"
      label={t("Repeat new password")}
      autocomplete="new-password"
      minlength={10}
      required
    />

    {#if error}<p class="form-error" role="alert">{error}</p>{/if}
    <button class="button primary submit" type="submit" disabled={busy}>
      {#if busy}<LoaderCircle class="spin" size={17} />{/if}
      {t("Change password")}
    </button>
    <button
      class="button ghost"
      type="button"
      disabled={busy}
      onclick={signOut}
    >
      <LogOut size={16} />
      {t("Sign out instead")}
    </button>
  </form>
</main>

<style>
  .password-canvas {
    display: grid;
    min-height: 100vh;
    padding: 1.25rem;
    place-items: center;
    background:
      radial-gradient(circle at 15% 10%, var(--accent-wash), transparent 34rem),
      var(--canvas);
  }
  .password-card {
    display: grid;
    width: min(100%, 31rem);
    gap: 1rem;
    padding: clamp(1.5rem, 4vw, 2.4rem);
  }
  .password-card h1,
  .password-card p {
    margin: 0;
  }
  .password-card h1 {
    font-size: clamp(1.8rem, 5vw, 2.7rem);
  }
  .password-icon {
    display: grid;
    width: 3rem;
    height: 3rem;
    place-items: center;
    border-radius: 0.85rem;
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .account-line {
    display: grid;
    gap: 0.12rem;
    padding: 0.8rem 0;
    border-block: 1px solid var(--line);
    font-size: 0.8rem;
  }
  .account-line span {
    color: var(--muted);
    font-size: 0.72rem;
  }
  .submit {
    width: 100%;
    margin-top: 0.2rem;
  }
</style>
