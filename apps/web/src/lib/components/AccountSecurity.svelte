<script lang="ts">
  import KeyRound from "@lucide/svelte/icons/key-round";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import LogOut from "@lucide/svelte/icons/log-out";
  import UserRound from "@lucide/svelte/icons/user-round";
  import Smartphone from "@lucide/svelte/icons/smartphone";
  import X from "@lucide/svelte/icons/x";
  import { resolve } from "$app/paths";
  import {
    buildSignInGrant,
    parseConnectionTrustMaterial,
    formatCountdown,
    signInSecondsRemaining,
    isUuid,
  } from "$lib/phoneSignIn";
  import type {
    ConnectionStatus,
    PairingGrantIssueResponse,
    SignInGrantState,
    ConnectionArtifactKind,
  } from "$lib/phoneSignIn";
  import { onMount, tick } from "svelte";
  import DeleteAccount from "$lib/components/DeleteAccount.svelte";
  import Dialog from "$lib/components/Dialog.svelte";
  import { encode } from "uqr";
  import { api, ApiError } from "$lib/api/client";
  import { createDomainConnectQrUri } from "$lib/domainConnectQr";
  import { fetchPublicPairingUri } from "$lib/helpPairingQr";
  import PasswordInput from "$lib/components/PasswordInput.svelte";
  import SecondFactorCard from "$lib/components/SecondFactorCard.svelte";
  import { authState, changePassword, logout } from "$lib/stores/auth";
  import { notify } from "$lib/stores/toasts";
  import Rich from "$lib/components/Rich.svelte";
  import { rich, t } from "$lib/i18n";

  let busy = $state("");
  let currentPassword = $state("");
  let newPassword = $state("");
  let confirmation = $state("");
  let passwordError = $state("");
  let connectionArtifact = $state<string | null>(null);
  let connectionArtifactKind = $state<ConnectionArtifactKind>("loading");
  let signInGrant = $state<SignInGrantState | null>(null);
  let signInGrantError = $state("");
  let signInGrantBusy = $state(false);
  let signInGrantNow = $state(Date.now());
  let disposed = false;
  let connectionGeneration = 0;
  let connectionAbort: AbortController | null = null;
  let signInGrantTimer: number | null = null;
  let signInCloseButton = $state<HTMLButtonElement>();
  let signInReturnFocus = $state<HTMLElement | null>(null);
  const ROLES: Record<string, string> = {
    owner: t("owner"),
    admin: t("admin"),
    member: t("member"),
  };

  onMount(() => {
    void loadConnectionArtifact();
    return () => {
      disposed = true;
      connectionAbort?.abort();
      stopSignInGrantCountdown();
      if (signInGrant && !signInGrantBusy) void revokeSignInGrant(signInGrant);
    };
  });

  async function loadConnectionArtifact(): Promise<void> {
    if (disposed || signInGrantBusy || signInGrant !== null || busy) return;
    const generation = ++connectionGeneration;
    const current = () => !disposed && generation === connectionGeneration;
    connectionAbort?.abort();
    connectionAbort = new AbortController();
    const signal = connectionAbort.signal;
    connectionArtifactKind = "loading";
    connectionArtifact = null;
    try {
      const [privatePairing, status] = await Promise.all([
        fetchPublicPairingUri(fetch, signal),
        api<ConnectionStatus>("/auth/status", { signal }),
      ]);
      if (!current()) return;
      if (privatePairing !== null) {
        connectionArtifact = privatePairing;
        connectionArtifactKind = "pairing";
        return;
      }
      const domainConnect =
        status.canonical_origin !== null && status.installation_id !== null
          ? createDomainConnectQrUri(
              status.canonical_origin,
              status.installation_id,
            )
          : null;
      connectionArtifact = domainConnect;
      connectionArtifactKind =
        domainConnect === null ? "unavailable" : "domain";
    } catch {
      if (current()) connectionArtifactKind = "unavailable";
    }
  }

  const connectionQr = $derived.by(() => {
    if (connectionArtifact === null) return null;
    try {
      return encode(connectionArtifact, { border: 4, ecc: "M" });
    } catch {
      return null;
    }
  });
  const connectionQrModules = $derived(connectionQr?.data.flat() ?? []);

  const signInQr = $derived.by(() => {
    if (signInGrant === null) return null;
    try {
      return encode(signInGrant.uri, { border: 4, ecc: "M" });
    } catch {
      return null;
    }
  });
  const signInQrModules = $derived(signInQr?.data.flat() ?? []);
  const signInGrantSecondsRemaining = $derived.by(() =>
    signInSecondsRemaining(signInGrant?.expiresAt ?? null, signInGrantNow),
  );

  function stopSignInGrantCountdown(): void {
    if (signInGrantTimer !== null) {
      window.clearInterval(signInGrantTimer);
      signInGrantTimer = null;
    }
  }

  function startSignInGrantCountdown(): void {
    stopSignInGrantCountdown();
    signInGrantNow = Date.now();
    signInGrantTimer = window.setInterval(() => {
      signInGrantNow = Date.now();
    }, 1000);
  }

  async function createSignInGrant(): Promise<void> {
    let issued: PairingGrantIssueResponse | null = null;
    try {
      const material = parseConnectionTrustMaterial(
        connectionArtifact,
        connectionArtifactKind,
      );
      const fallback =
        $authState.status === "authenticated"
          ? {
              accountName:
                $authState.session.account.display_name ||
                $authState.session.account.email,
              workspaceName: $authState.session.workspace.name,
            }
          : {
              accountName: t("Pandary account"),
              workspaceName: t("Pandary workspace"),
            };
      issued = await api<PairingGrantIssueResponse>("/auth/pairing-grants", {
        method: "POST",
        json: { installation_id: material.installationId },
      });
      if (disposed) {
        await discardIssuedGrant(issued);
        return;
      }
      signInGrant = buildSignInGrant(material, issued, fallback, Date.now());
      startSignInGrantCountdown();
    } catch (reason) {
      if (issued) await discardIssuedGrant(issued);
      if (!disposed)
        signInGrantError =
          reason instanceof Error
            ? reason.message
            : t("A phone sign-in QR could not be created.");
    }
  }

  async function discardIssuedGrant(
    value: PairingGrantIssueResponse,
  ): Promise<void> {
    if (!isUuid(value.id)) return;
    try {
      await api<void>(`/auth/pairing-grants/${value.id}/revoke`, {
        method: "POST",
      });
    } catch (reason) {
      if (!disposed)
        notify(
          reason instanceof Error
            ? reason.message
            : t("The undisplayed sign-in QR could not be revoked."),
          "danger",
        );
    }
  }

  async function issueSignInGrant(): Promise<void> {
    if (disposed || busy || signInGrantBusy || signInGrant !== null) return;
    signInReturnFocus =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    signInGrantError = "";
    signInGrantBusy = true;
    try {
      await createSignInGrant();
    } finally {
      if (!disposed) {
        signInGrantBusy = false;
        await tick();
        if (!disposed && signInGrant !== null) signInCloseButton?.focus();
      }
    }
  }

  async function revokeSignInGrant(value: SignInGrantState): Promise<boolean> {
    if (Date.parse(value.expiresAt) <= Date.now()) return true;
    try {
      await api<void>(`/auth/pairing-grants/${value.id}/revoke`, {
        method: "POST",
      });
      return true;
    } catch (reason) {
      if (!disposed)
        signInGrantError =
          reason instanceof Error
            ? reason.message
            : t("The phone sign-in QR could not be revoked.");
      return false;
    }
  }

  function clearSignInGrant(): void {
    stopSignInGrantCountdown();
    signInGrant = null;
  }

  async function cancelSignInGrant(): Promise<void> {
    if (disposed || signInGrantBusy || !signInGrant) return;
    signInGrantBusy = true;
    signInGrantError = "";
    try {
      if (await revokeSignInGrant(signInGrant)) {
        if (!disposed) clearSignInGrant();
      }
    } finally {
      if (!disposed) {
        signInGrantBusy = false;
      }
    }
  }

  async function regenerateSignInGrant(): Promise<void> {
    if (disposed || signInGrantBusy || busy) return;
    signInGrantBusy = true;
    signInGrantError = "";
    try {
      if (signInGrant !== null && !(await revokeSignInGrant(signInGrant)))
        return;
      if (disposed) return;
      clearSignInGrant();
      await createSignInGrant();
    } finally {
      if (!disposed) {
        signInGrantBusy = false;
        await tick();
        if (!disposed && signInGrant !== null) signInCloseButton?.focus();
      }
    }
  }

  async function submitPassword(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (disposed || busy || signInGrantBusy || signInGrant !== null) return;
    passwordError = "";
    if (newPassword !== confirmation) {
      passwordError = t("The new passwords do not match.");
      return;
    }
    busy = "password";
    try {
      await changePassword(currentPassword, newPassword);
      if (disposed) return;
      currentPassword = "";
      newPassword = "";
      confirmation = "";
      notify(
        t("Password changed. Other sessions were signed out."),
        "positive",
      );
    } catch (reason) {
      if (disposed) return;
      passwordError =
        reason instanceof ApiError
          ? reason.message
          : t("The password could not be changed.");
    } finally {
      if (!disposed) busy = "";
    }
  }

  async function signOut(): Promise<void> {
    if (disposed || busy || signInGrantBusy || signInGrant !== null) return;
    busy = "logout";
    try {
      await logout();
    } catch (reason) {
      if (!disposed)
        notify(
          reason instanceof Error ? reason.message : t("Could not sign out."),
          "danger",
        );
    } finally {
      if (!disposed) busy = "";
    }
  }
</script>

<div class="account-layout">
  <div class="account-column">
    <section class="card identity-card">
      <div class="section-heading">
        <span class="section-icon"><UserRound size={20} /></span>
        <div>
          <h2>{t("Signed-in account")}</h2>
          <p class="muted small-copy">
            {t("Your identity in this workspace.")}
          </p>
        </div>
      </div>
      {#if $authState.status === "authenticated"}
        <div class="account-summary">
          <span class="account-avatar">
            {($authState.session.account.display_name ||
              $authState.session.account.email)[0]?.toUpperCase()}
          </span>
          <div>
            <strong
              >{$authState.session.account.display_name ||
                t("Pandary user")}</strong
            >
            <span>{$authState.session.account.email}</span>
            <small>
              {ROLES[$authState.session.role] ?? $authState.session.role} ·
              {$authState.session.workspace.name} ·
              {$authState.session.workspace.slug}
            </small>
          </div>
        </div>
      {/if}
      <button
        class="button ghost"
        type="button"
        disabled={busy !== "" || signInGrantBusy || signInGrant !== null}
        onclick={signOut}
      >
        <LogOut size={16} />
        {t("Sign out on this browser")}
      </button>
    </section>
    {#if $authState.status === "authenticated"}
      <SecondFactorCard
        account={$authState.session.account.email}
        disabled={busy !== "" || signInGrantBusy || signInGrant !== null}
      />
    {/if}
  </div>

  <form class="card identity-card" onsubmit={submitPassword}>
    <div class="section-heading">
      <span class="section-icon"><KeyRound size={20} /></span>
      <div>
        <h2>{t("Change password")}</h2>
        <p class="muted small-copy">
          {t("Other sessions are revoked after a successful change.")}
        </p>
      </div>
    </div>
    <PasswordInput
      disabled={busy !== "" || signInGrantBusy || signInGrant !== null}
      bind:value={currentPassword}
      inputId="account-current-password"
      label={t("Current password")}
      autocomplete="current-password"
      required
    />
    <PasswordInput
      disabled={busy !== "" || signInGrantBusy || signInGrant !== null}
      bind:value={newPassword}
      inputId="account-new-password"
      label={t("New password")}
      autocomplete="new-password"
      minlength={10}
      required
    />
    <PasswordInput
      disabled={busy !== "" || signInGrantBusy || signInGrant !== null}
      bind:value={confirmation}
      inputId="account-confirm-password"
      label={t("Repeat new password")}
      autocomplete="new-password"
      minlength={10}
      required
    />
    {#if passwordError}<p class="form-error" role="alert">
        {passwordError}
      </p>{/if}
    <button
      class="button primary"
      type="submit"
      disabled={busy !== "" || signInGrantBusy || signInGrant !== null}
    >
      {#if busy === "password"}<LoaderCircle class="spin" size={16} />{/if}
      {t("Change password")}
    </button>
  </form>
</div>

<section
  class="card connection-card"
  id="connect-phone"
  aria-labelledby="connect-phone-title"
>
  <div class="section-heading connection-heading">
    <span class="section-icon"><Smartphone size={20} /></span>
    <div>
      <h2 id="connect-phone-title">{t("Connect a phone")}</h2>
      <p class="muted small-copy">
        {t("Open Android's Server & account screen, then scan this QR.")}
      </p>
    </div>
    <button
      class="button small ghost"
      type="button"
      disabled={connectionArtifactKind === "loading" ||
        busy !== "" ||
        signInGrantBusy ||
        signInGrant !== null}
      onclick={loadConnectionArtifact}>{t("Regenerate")}</button
    >
  </div>
  {#if connectionArtifact !== null && connectionQr !== null}
    <div class="connection-qr-content">
      <figure class="connection-qr-card">
        <div
          class="connection-qr"
          role="img"
          aria-label={connectionArtifactKind === "pairing"
            ? t("Android private-CA pairing QR code")
            : t("Android public domain connection QR code")}
          style:--qr-columns={connectionQr.size}
        >
          {#each connectionQrModules as dark, moduleIndex (moduleIndex)}
            <span class:dark class="qr-module" aria-hidden="true"></span>
          {/each}
        </div>
      </figure>
      <div class="connection-copy">
        {#if connectionArtifactKind === "pairing"}
          <p>
            {t(
              "This server uses its installed private-CA pairing artifact. Android will show the CA fingerprint; compare it before confirming trust.",
            )}
          </p>
          <a href={resolve("/help")}
            >{t("Open the private-LAN pairing instructions")}</a
          >
        {:else}
          <p>
            {t(
              "This public-domain QR contains only this server's canonical HTTPS origin and installation ID. Android validates the platform certificate and rechecks that exact identity before sign-in.",
            )}
          </p>
          <code>{connectionArtifact}</code>
        {/if}
      </div>
    </div>
  {:else if connectionArtifactKind === "loading"}
    <p class="empty-row">
      <LoaderCircle class="spin" size={16} />
      {t("Preparing a connection QR…")}
    </p>
  {:else}
    <p class="empty-row">
      {t(
        "A connection QR is not available for this server. For a private-LAN server, use its verified pairing artifact; otherwise enter the exact public HTTPS address in Android.",
      )}
    </p>
  {/if}
  <div class="phone-signin-action">
    <div>
      <strong>{t("Sign in this phone")}</strong>
      <p class="muted small-copy">
        {t(
          "Create a separate, one-use QR that grants this workspace account to an Android phone for 90 seconds.",
        )}
      </p>
    </div>
    <button
      class="button primary"
      type="button"
      disabled={connectionArtifactKind === "loading" ||
        connectionArtifactKind === "unavailable" ||
        busy !== "" ||
        signInGrantBusy ||
        signInGrant !== null}
      onclick={issueSignInGrant}
    >
      {#if signInGrantBusy}<LoaderCircle class="spin" size={16} />{/if}
      {t("Sign in this phone")}
    </button>
  </div>
  {#if signInGrantError && signInGrant === null}
    <p class="form-error pairing-grant-error" role="alert">
      {signInGrantError}
    </p>
  {/if}
</section>

{#if signInGrant !== null}
  <Dialog
    labelledby="pairing-grant-title"
    closeOnBackdrop={false}
    busy={signInGrantBusy}
    returnFocus={signInReturnFocus}
    onclose={() => void cancelSignInGrant()}
  >
    <div class="card pairing-grant-dialog">
      <div class="pairing-grant-heading">
        <div>
          <p class="eyebrow">{t("One-use phone sign-in")}</p>
          <h2 id="pairing-grant-title">{t("Scan this QR on the phone")}</h2>
        </div>
        <button
          class="icon-button"
          type="button"
          data-autofocus
          bind:this={signInCloseButton}
          aria-label={t("Close phone sign-in QR")}
          title={t("Cancel and revoke QR")}
          disabled={signInGrantBusy}
          onclick={cancelSignInGrant}><X size={18} /></button
        >
      </div>
      <div class="pairing-grant-content">
        {#if signInGrantSecondsRemaining > 0 && signInQr !== null}
          <figure class="pairing-grant-qr-card">
            <div
              class="connection-qr pairing-grant-qr"
              role="img"
              aria-label={t("One-use phone sign-in QR code")}
              style:--qr-columns={signInQr.size}
            >
              {#each signInQrModules as dark, moduleIndex (moduleIndex)}
                <span class:dark class="qr-module" aria-hidden="true"></span>
              {/each}
            </div>
            <figcaption>
              <Rich
                parts={rich(
                  "Expires in <strong>{signInGrantSecondsRemaining}</strong>",
                  {
                    signInGrantSecondsRemaining: formatCountdown(
                      signInGrantSecondsRemaining,
                    ),
                  },
                )}
              />
            </figcaption>
          </figure>
        {:else}
          <p class="pairing-grant-expired" role="status">
            {t("This sign-in QR has expired. Generate a new one to continue.")}
          </p>
        {/if}
        <div class="pairing-grant-details">
          <p><strong>{t("Account")}</strong> {signInGrant.accountName}</p>
          <p><strong>{t("Workspace")}</strong> {signInGrant.workspaceName}</p>
          <p class="pairing-grant-warning">
            {t(
              "Anyone who can see this QR can use it once before it expires. Do not send a screenshot or show it on a public stream.",
            )}
          </p>
        </div>
      </div>
      {#if signInGrantError}<p class="form-error" role="alert">
          {signInGrantError}
        </p>{/if}
      <div class="pairing-grant-actions">
        <button
          class="button primary"
          type="button"
          disabled={signInGrantBusy}
          aria-label={t("Regenerate phone sign-in QR")}
          onclick={regenerateSignInGrant}
        >
          {#if signInGrantBusy}<LoaderCircle class="spin" size={16} />{/if}
          {t("Regenerate")}
        </button>
        <button
          class="button ghost"
          type="button"
          disabled={signInGrantBusy}
          onclick={cancelSignInGrant}>{t("Cancel and revoke")}</button
        >
      </div>
    </div>
  </Dialog>
{/if}

{#if $authState.status === "authenticated"}
  <DeleteAccount
    account={$authState.session.account.email}
    disabled={busy !== "" || signInGrantBusy || signInGrant !== null}
  />
{/if}

<style>
  .account-layout {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 1rem;
  }
  .account-column {
    display: grid;
    align-content: start;
    gap: 1rem;
  }
  .identity-card {
    display: grid;
    align-content: start;
    gap: 1rem;
    padding: 1.15rem;
  }
  .section-heading {
    display: flex;
    align-items: center;
    justify-content: flex-start;
    gap: 0.75rem;
    margin: 0;
  }
  .section-heading h2,
  .section-heading p {
    margin: 0;
  }
  .section-icon {
    display: grid;
    flex: 0 0 2.6rem;
    width: 2.6rem;
    height: 2.6rem;
    place-items: center;
    border-radius: 0.75rem;
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .account-summary {
    display: flex;
    align-items: center;
    gap: 0.8rem;
    padding-block: 0.25rem 0.75rem;
    border-bottom: 1px solid var(--line);
  }
  .account-avatar {
    display: grid;
    width: 3rem;
    height: 3rem;
    place-items: center;
    border-radius: 50%;
    background: var(--ink);
    color: var(--paper);
    font-weight: 760;
  }
  .account-summary > div {
    display: grid;
  }
  .account-summary span,
  .account-summary small {
    color: var(--muted);
    font-size: 0.75rem;
  }
  .connection-card {
    margin-top: 1rem;
  }
  .phone-signin-action {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    margin: 0 1rem 1rem;
    padding: 0.9rem 1rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
    background: var(--raised);
  }
  .phone-signin-action strong {
    font-size: 0.82rem;
  }
  .phone-signin-action p {
    max-width: 38rem;
    margin: 0.2rem 0 0;
  }
  .pairing-grant-error {
    margin: 0 1rem 1rem;
  }
  .pairing-grant-dialog {
    width: min(100%, 42rem);
    max-height: calc(100vh - 2.4rem);
    overflow: auto;
    padding: 1.2rem;
  }
  .pairing-grant-heading,
  .pairing-grant-actions {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
  }
  .pairing-grant-heading h2 {
    margin: 0;
  }
  .pairing-grant-content {
    display: grid;
    grid-template-columns: minmax(12rem, 17rem) minmax(0, 1fr);
    gap: 1.1rem;
    margin-top: 1rem;
    align-items: center;
  }
  .pairing-grant-qr-card {
    margin: 0;
    padding: 0.65rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
    background: white;
  }
  .pairing-grant-qr {
    width: 100%;
  }
  .pairing-grant-qr-card figcaption {
    margin-top: 0.55rem;
    color: #1f2937;
    font-size: 0.78rem;
    text-align: center;
  }
  .pairing-grant-details {
    min-width: 0;
  }
  .pairing-grant-details p {
    margin: 0.55rem 0;
    color: var(--muted);
    font-size: 0.82rem;
  }
  .pairing-grant-details strong {
    display: block;
    color: var(--ink);
    font-size: 0.72rem;
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }
  .pairing-grant-warning {
    padding: 0.75rem;
    border: 1px solid color-mix(in srgb, var(--warning) 40%, var(--line));
    border-radius: 0.65rem;
    background: var(--warning-wash);
    color: var(--ink) !important;
    line-height: 1.5;
  }
  .pairing-grant-expired {
    margin: 0;
    padding: 1.5rem 1rem;
    border: 1px dashed var(--line);
    border-radius: 0.75rem;
    color: var(--muted);
    text-align: center;
  }
  .pairing-grant-actions {
    justify-content: flex-end;
    margin-top: 1rem;
  }
  .connection-qr-content {
    display: grid;
    grid-template-columns: minmax(9rem, 13rem) minmax(0, 1fr);
    gap: 1rem;
    padding: 0 1rem 1rem;
  }
  .connection-qr-card {
    width: 100%;
    margin: 0;
    padding: 0.65rem;
    border: 1px solid var(--line);
    border-radius: 0.7rem;
    background: white;
  }
  .connection-qr {
    display: grid;
    width: 100%;
    aspect-ratio: 1;
    grid-template-columns: repeat(var(--qr-columns), minmax(0, 1fr));
    overflow: hidden;
    background: white;
  }
  .qr-module {
    min-width: 0;
    min-height: 0;
    background: white;
  }
  .qr-module.dark {
    background: #111827;
  }
  .connection-copy {
    align-self: center;
    min-width: 0;
  }
  .connection-copy p {
    margin-top: 0;
    color: var(--muted);
    font-size: 0.78rem;
    line-height: 1.5;
  }
  .connection-copy code {
    display: block;
    overflow-wrap: anywhere;
    color: var(--muted);
    font-size: 0.68rem;
  }
  .connection-heading {
    padding: 1rem;
  }
  .connection-heading .button {
    margin-left: auto;
  }
  .empty-row {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin: 0;
    padding: 1rem;
    border-top: 1px solid var(--line);
    color: var(--muted);
  }
  @media (max-width: 820px) {
    .account-layout {
      grid-template-columns: 1fr;
    }
    .connection-qr-content {
      grid-template-columns: minmax(0, 12rem) minmax(0, 1fr);
    }
  }
  @media (max-width: 520px) {
    .phone-signin-action,
    .pairing-grant-actions {
      align-items: stretch;
      flex-direction: column;
    }
    .connection-qr-content {
      grid-template-columns: minmax(0, 14rem);
    }
    .pairing-grant-content {
      grid-template-columns: minmax(0, 1fr);
    }
  }
</style>
