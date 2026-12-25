<script lang="ts">
  import CircleUserRound from "@lucide/svelte/icons/circle-user-round";
  import History from "@lucide/svelte/icons/history";
  import KeyRound from "@lucide/svelte/icons/key-round";
  import Laptop from "@lucide/svelte/icons/laptop";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import RefreshCw from "@lucide/svelte/icons/refresh-cw";
  import Shield from "@lucide/svelte/icons/shield";
  import Smartphone from "@lucide/svelte/icons/smartphone";
  import UserPlus from "@lucide/svelte/icons/user-plus";
  import X from "@lucide/svelte/icons/x";
  import { onMount } from "svelte";
  import { api, ApiError } from "$lib/api/client";
  import { appendPage, nextPagePath } from "$lib/api/paging";
  import ConfirmIdentityDialog from "$lib/components/ConfirmIdentityDialog.svelte";
  import LoadMore from "$lib/components/LoadMore.svelte";
  import PasswordInput from "$lib/components/PasswordInput.svelte";
  import type {
    IdentityAuditEvent,
    IdentityDevice,
    IdentityDevicePage,
    IdentitySession,
    IdentitySessionPage,
    WorkspaceMember,
  } from "$lib/api/types";
  import type { IdentityProof } from "$lib/secondFactor";
  import { authState, refreshAuth } from "$lib/stores/auth";
  import { notify } from "$lib/stores/toasts";
  import { locale, t, tc } from "$lib/i18n";

  const ROLE_LABELS: Record<string, string> = {
    owner: t("owner"),
    admin: t("admin"),
    member: t("member"),
    revoked: tc("member", "revoked"),
  };
  const CLIENT_KIND_LABELS: Record<string, string> = {
    web: t("web"),
    mobile: t("mobile"),
    integration: t("integration"),
  };
  const PLATFORM_LABELS: Record<string, string> = {
    android: t("android"),
    web: t("web"),
    other: t("other"),
  };
  const SUBJECT_TYPE_LABELS: Record<string, string> = {
    account: t("account"),
    auth_session: t("session"),
    device: t("device"),
    integration_token: t("integration credential"),
    workspace: t("workspace"),
    workspace_member: t("workspace member"),
  };
  const AUDIT_ACTION_LABELS: Record<string, string> = {
    "identity.account_deleted": t("account deleted"),
    "identity.account_disabled": t("account disabled"),
    "identity.account_enabled": t("account enabled"),
    "identity.device_revoked": t("device revoked"),
    "identity.member_attached": t("member attached"),
    "identity.member_created": t("member created"),
    "identity.member_updated": t("member updated"),
    "identity.ownership_transferred": t("ownership transferred"),
    "identity.password_reset": t("password reset"),
    "identity.second_factor_disabled": t("second factor disabled"),
    "identity.session_revoked": t("session revoked"),
    "identity.workspace_created": t("workspace created"),
    "integration.issued": t("integration credential issued"),
    "integration.revoked": t("integration credential revoked"),
  };
  const label = (labels: Record<string, string>, value: string) =>
    labels[value] ?? value;
  const auditActionLabel = (action: string) =>
    AUDIT_ACTION_LABELS[action] ??
    action.replace("identity.", "").replaceAll("_", " ");
  const platformLabel = (platform: string) =>
    PLATFORM_LABELS[platform] ?? platform;

  let members = $state<WorkspaceMember[]>([]);
  const SESSIONS_PATH = "/identity/sessions?all_accounts=true";
  const DEVICES_PATH = "/identity/devices?all_accounts=true";

  let sessions = $state<IdentitySession[]>([]);
  let devices = $state<IdentityDevice[]>([]);
  let sessionTotal = $state(0);
  let deviceTotal = $state(0);
  let activeSessionCount = $state(0);
  let trustedDeviceCount = $state(0);
  let sessionCursor = $state<string | null>(null);
  let deviceCursor = $state<string | null>(null);
  let loadingMore = $state("");
  let audit = $state<IdentityAuditEvent[]>([]);
  let loading = $state(true);
  let busy = $state("");
  let error = $state("");

  let email = $state("");
  let displayName = $state("");
  let temporaryPassword = $state("");
  let role = $state<"admin" | "member">("member");
  let memberMode = $state<"new" | "existing">("new");
  let resetMemberId = $state<string | null>(null);
  let resetPassword = $state("");
  let nextOwner = $state<WorkspaceMember | null>(null);

  const actorRole = $derived(
    $authState.status === "authenticated" ? $authState.session.role : "member",
  );

  onMount(() => void load());

  async function load(): Promise<void> {
    loading = true;
    error = "";
    try {
      let sessionPage: IdentitySessionPage;
      let devicePage: IdentityDevicePage;
      let activeSessions: IdentitySessionPage;
      let trustedDevices: IdentityDevicePage;
      [
        members,
        sessionPage,
        devicePage,
        activeSessions,
        trustedDevices,
        audit,
      ] = await Promise.all([
        api<WorkspaceMember[]>("/identity/members"),
        api<IdentitySessionPage>(SESSIONS_PATH),
        api<IdentityDevicePage>(DEVICES_PATH),
        api<IdentitySessionPage>(`${SESSIONS_PATH}&active_only=true&limit=1`),
        api<IdentityDevicePage>(`${DEVICES_PATH}&active_only=true&limit=1`),
        api<IdentityAuditEvent[]>("/identity/audit?limit=200"),
      ]);
      sessions = sessionPage.items;
      sessionTotal = sessionPage.total;
      sessionCursor = sessionPage.next_cursor;
      devices = devicePage.items;
      deviceTotal = devicePage.total;
      deviceCursor = devicePage.next_cursor;
      activeSessionCount = activeSessions.total;
      trustedDeviceCount = trustedDevices.total;
    } catch (reason) {
      error =
        reason instanceof Error
          ? reason.message
          : t("Identity administration could not be loaded.");
    } finally {
      loading = false;
    }
  }

  async function loadMore(register: "sessions" | "devices"): Promise<void> {
    const cursor = register === "sessions" ? sessionCursor : deviceCursor;
    if (loadingMore || !cursor) return;
    loadingMore = register;
    try {
      if (register === "sessions") {
        const page = await api<IdentitySessionPage>(
          nextPagePath(SESSIONS_PATH, cursor),
        );
        sessions = appendPage(sessions, page.items, (row) => row.id);
        sessionTotal = page.total;
        sessionCursor = page.next_cursor;
      } else {
        const page = await api<IdentityDevicePage>(
          nextPagePath(DEVICES_PATH, cursor),
        );
        devices = appendPage(devices, page.items, (row) => row.id);
        deviceTotal = page.total;
        deviceCursor = page.next_cursor;
      }
    } catch (reason) {
      notify(
        reason instanceof Error
          ? reason.message
          : register === "sessions"
            ? t("More sessions could not be loaded.")
            : t("More devices could not be loaded."),
        "danger",
      );
    } finally {
      loadingMore = "";
    }
  }

  async function createMember(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    busy = "create";
    error = "";
    try {
      if (memberMode === "existing") {
        await api<WorkspaceMember>("/identity/members/attach", {
          method: "POST",
          json: { email, role },
        });
      } else {
        await api<WorkspaceMember>("/identity/members", {
          method: "POST",
          json: {
            email,
            display_name: displayName || null,
            temporary_password: temporaryPassword,
            role,
            must_change_password: true,
          },
        });
      }
      email = "";
      displayName = "";
      temporaryPassword = "";
      role = "member";
      notify(
        memberMode === "existing"
          ? t("Existing account added to this workspace.")
          : t(
              "Account created. Share the temporary password through a separate secure channel.",
            ),
        "positive",
      );
      await load();
    } catch (reason) {
      error =
        reason instanceof ApiError
          ? reason.message
          : t("The account could not be created.");
    } finally {
      busy = "";
    }
  }

  function canManage(member: WorkspaceMember): boolean {
    if (member.role === "owner") return false;
    if (actorRole === "owner") return true;
    return actorRole === "admin" && member.role === "member";
  }

  async function updateMember(
    member: WorkspaceMember,
    patch: { role?: "admin" | "member"; active?: boolean },
  ): Promise<void> {
    busy = `member:${member.id}`;
    error = "";
    try {
      await api<WorkspaceMember>(`/identity/members/${member.id}`, {
        method: "PATCH",
        json: { expected_version: member.version, ...patch },
      });
      notify(t("Membership updated."), "positive");
      await load();
    } catch (reason) {
      error =
        reason instanceof ApiError
          ? reason.message
          : t("The membership could not be updated.");
      await load();
    } finally {
      busy = "";
    }
  }

  /** The server hands over only to an administrator who can sign in. */
  function canOwn(member: WorkspaceMember): boolean {
    return (
      actorRole === "owner" &&
      member.role === "admin" &&
      member.active &&
      !member.must_change_password
    );
  }

  function personName(member: WorkspaceMember): string {
    return member.display_name || member.email;
  }

  async function handOver(proof: IdentityProof): Promise<void> {
    if (!nextOwner) return;
    await api("/identity/workspace/transfer-ownership", {
      method: "POST",
      json: {
        membership_id: nextOwner.id,
        expected_membership_version: nextOwner.version,
        ...proof,
      },
    });
    notify(
      t("{nextOwner} is the owner now.", { nextOwner: personName(nextOwner) }),
      "positive",
    );
    nextOwner = null;
    // The role of this session changed with it.
    await refreshAuth();
    await load();
  }

  async function resetMemberPassword(
    event: SubmitEvent,
    member: WorkspaceMember,
  ): Promise<void> {
    event.preventDefault();
    busy = `reset:${member.id}`;
    error = "";
    try {
      await api<void>(`/identity/members/${member.id}/reset-password`, {
        method: "POST",
        json: { temporary_password: resetPassword, must_change_password: true },
      });
      resetPassword = "";
      resetMemberId = null;
      notify(
        t(
          "Temporary password set. Every existing session for this account was revoked.",
        ),
        "positive",
      );
      await load();
    } catch (reason) {
      error =
        reason instanceof ApiError
          ? reason.message
          : t("The password could not be reset.");
    } finally {
      busy = "";
    }
  }

  async function revokeSession(value: IdentitySession): Promise<void> {
    busy = `session:${value.id}`;
    try {
      await api<void>(`/identity/sessions/${value.id}/revoke`, {
        method: "POST",
      });
      if (value.current) {
        await refreshAuth();
        return;
      }
      notify(t("Session revoked."), "positive");
      await load();
    } catch (reason) {
      notify(
        reason instanceof Error
          ? reason.message
          : t("The session could not be revoked."),
        "danger",
      );
    } finally {
      busy = "";
    }
  }

  async function revokeDevice(value: IdentityDevice): Promise<void> {
    busy = `device:${value.id}`;
    try {
      await api<void>(`/identity/devices/${value.id}/revoke`, {
        method: "POST",
      });
      if (value.current) {
        await refreshAuth();
        return;
      }
      notify(t("Device and its active sessions revoked."), "positive");
      await load();
    } catch (reason) {
      notify(
        reason instanceof Error
          ? reason.message
          : t("The device could not be revoked."),
        "danger",
      );
    } finally {
      busy = "";
    }
  }

  function when(value: string | null): string {
    if (!value) return t("Never");
    return new Intl.DateTimeFormat(locale(), {
      dateStyle: "medium",
      timeStyle: "short",
    }).format(new Date(value));
  }

  function actorName(accountId: string | null): string {
    if (!accountId) return t("System");
    const member = members.find((value) => value.account_id === accountId);
    return member?.display_name || member?.email || accountId.slice(0, 8);
  }
</script>

{#if error}<p class="form-error identity-error" role="alert">{error}</p>{/if}

<div class="identity-grid">
  <form class="card create-card" onsubmit={createMember}>
    <div class="section-heading">
      <span class="section-icon"><UserPlus size={20} /></span>
      <div>
        <h2>{t("Add a person")}</h2>
        <p class="muted small-copy">
          {t(
            "Create an account, or add someone who already belongs to another workspace.",
          )}
        </p>
      </div>
    </div>
    <div class="member-mode" aria-label={t("Person account type")}>
      <button
        class:active={memberMode === "new"}
        type="button"
        onclick={() => (memberMode = "new")}>{t("New account")}</button
      ><button
        class:active={memberMode === "existing"}
        type="button"
        onclick={() => (memberMode = "existing")}
        >{t("Existing account")}</button
      >
    </div>
    <label class="field"
      ><span>{t("Email")}</span><input
        class="input"
        bind:value={email}
        type="email"
        autocomplete="off"
        required
      /></label
    >
    {#if memberMode === "new"}
      <label class="field"
        ><span>{t("Display name")} <small>{t("optional")}</small></span><input
          class="input"
          bind:value={displayName}
          autocomplete="off"
          maxlength="160"
        /></label
      >
      <PasswordInput
        bind:value={temporaryPassword}
        inputId="new-member-temporary-password"
        label={t("Temporary password")}
        autocomplete="new-password"
        minlength={10}
        required
        help={t(
          "Pandary will block catalogue access until the person replaces it.",
        )}
      />
    {:else}
      <p class="muted small-copy existing-note">
        {t(
          "Their password is unchanged. For privacy, Pandary only confirms accounts you are allowed to attach.",
        )}
      </p>
    {/if}
    {#if actorRole === "owner"}
      <label class="field"
        ><span>{t("Role")}</span><select class="select" bind:value={role}
          ><option value="member">{t("Member")}</option><option value="admin"
            >{t("Administrator")}</option
          ></select
        ></label
      >
    {/if}
    <button class="button primary" type="submit" disabled={busy === "create"}>
      {#if busy === "create"}<LoaderCircle class="spin" size={16} />{/if}
      {memberMode === "existing" ? t("Add to workspace") : t("Create account")}
    </button>
  </form>

  <section class="card summary-card">
    <div class="section-heading">
      <span class="section-icon"><Shield size={20} /></span>
      <div>
        <h2>{t("Access summary")}</h2>
        <p class="muted small-copy">
          {t("Current records in this workspace.")}
        </p>
      </div>
    </div>
    <div class="summary-numbers">
      <span
        ><strong>{members.filter((value) => value.active).length}</strong><small
          >{t("active people")}</small
        ></span
      >
      <span
        ><strong>{activeSessionCount}</strong><small
          >{t("active sessions")}</small
        ></span
      >
      <span
        ><strong>{trustedDeviceCount}</strong><small
          >{t("trusted devices")}</small
        ></span
      >
    </div>
    <p class="muted small-copy">
      {t(
        "Revocation takes effect on the next API request. Mobile refresh reuse revokes the whole credential family.",
      )}
    </p>
    <button
      class="button small ghost"
      type="button"
      disabled={loading}
      onclick={load}><RefreshCw size={15} /> {t("Refresh records")}</button
    >
  </section>
</div>

<section class="card ledger-card">
  <div class="section-heading ledger-heading">
    <span class="section-icon"><CircleUserRound size={20} /></span>
    <div>
      <h2>{t("People & roles")}</h2>
      <p class="muted small-copy">
        {t(
          "Administrators manage members. Only the owner manages administrators, and can hand the workspace over to one of them.",
        )}
      </p>
    </div>
  </div>
  {#if loading}
    <p class="empty-row">
      <LoaderCircle class="spin" size={16} />
      {t("Loading people…")}
    </p>
  {:else}
    <div class="ledger-list">
      {#each members as member (member.id)}
        <div class:inactive={!member.active} class="member-row">
          <span class="avatar"
            >{(member.display_name || member.email)[0]?.toUpperCase()}</span
          >
          <div class="member-copy">
            <strong>{member.display_name || t("Pandary user")}</strong>
            <span>{member.email}</span>
            <small
              >{member.must_change_password
                ? t("Temporary password · version {version}", {
                    version: member.version,
                  })
                : t("Password established · version {version}", {
                    version: member.version,
                  })}</small
            >
          </div>
          <span class="status-pill" class:positive={member.active}
            >{member.active
              ? label(ROLE_LABELS, member.role)
              : label(ROLE_LABELS, "revoked")}</span
          >
          {#if canManage(member)}
            {#if actorRole === "owner"}
              <select
                class="select compact-select"
                value={member.role}
                disabled={busy === `member:${member.id}`}
                aria-label={t("Role for {email}", { email: member.email })}
                onchange={(event) =>
                  updateMember(member, {
                    role: (event.currentTarget as HTMLSelectElement).value as
                      "admin" | "member",
                  })}
                ><option value="member">{t("Member")}</option><option
                  value="admin">{t("Administrator")}</option
                ></select
              >
            {/if}
            <button
              class="button small ghost"
              type="button"
              disabled={busy === `member:${member.id}`}
              onclick={() => updateMember(member, { active: !member.active })}
            >
              {member.active ? tc("member", "Revoke") : t("Reactivate")}
            </button>
            <button
              class="button small ghost"
              type="button"
              onclick={() => {
                resetMemberId = resetMemberId === member.id ? null : member.id;
                resetPassword = "";
              }}
            >
              <KeyRound size={14} />
              {t("Reset")}
            </button>
            {#if canOwn(member)}
              <button
                class="button small ghost"
                type="button"
                onclick={() => (nextOwner = member)}>{t("Make owner")}</button
              >
            {/if}
          {/if}
        </div>
        {#if resetMemberId === member.id}
          <form
            class="reset-row"
            onsubmit={(event) => resetMemberPassword(event, member)}
          >
            <PasswordInput
              bind:value={resetPassword}
              inputId={`reset-password-${member.id}`}
              label={t("New temporary password for {email}", {
                email: member.email,
              })}
              autocomplete="new-password"
              minlength={10}
              required
            />
            <button
              class="button danger"
              type="submit"
              disabled={busy === `reset:${member.id}`}
              >{t("Reset & revoke sessions")}</button
            >
            <button
              class="button ghost"
              type="button"
              onclick={() => (resetMemberId = null)}>{t("Cancel")}</button
            >
          </form>
        {/if}
      {/each}
    </div>
  {/if}
</section>

{#if nextOwner}
  <ConfirmIdentityDialog
    title={t("Make {nextOwner} the owner?", {
      nextOwner: personName(nextOwner),
    })}
    confirm={t("Hand over")}
    action={handOver}
    onclose={() => (nextOwner = null)}
  >
    <p>
      {t(
        "{nextOwner} can then manage administrators and hand the workspace over again. You stay as an administrator, and cannot take this back yourself.",
        { nextOwner: personName(nextOwner) },
      )}
    </p>
  </ConfirmIdentityDialog>
{/if}

<div class="identity-grid lower-grid">
  <section class="card ledger-card">
    <div class="section-heading ledger-heading">
      <span class="section-icon"><Laptop size={20} /></span>
      <div>
        <h2>{t("Sessions")}</h2>
        <p class="muted small-copy">
          {t("Browser and mobile access credentials.")}
        </p>
      </div>
    </div>
    <div class="ledger-list compact-ledger">
      {#each sessions as value (value.id)}
        <div class:inactive={!value.active} class="access-row">
          <span class="device-icon"
            >{#if value.client_kind === "mobile"}<Smartphone
                size={17}
              />{:else}<Laptop size={17} />{/if}</span
          >
          <div>
            <strong>{value.account_email}</strong><span
              >{value.device_name ||
                label(CLIENT_KIND_LABELS, value.client_kind)} · {value.current
                ? t("current")
                : when(value.last_used_at)}</span
            >
          </div>
          {#if value.revoked_at === null}<button
              class="icon-button danger-button"
              type="button"
              aria-label={t("Revoke session")}
              disabled={busy === `session:${value.id}`}
              onclick={() => revokeSession(value)}><X size={15} /></button
            >{/if}
        </div>
      {/each}
    </div>
    <LoadMore
      shown={sessions.length}
      total={sessionTotal}
      hasMore={sessionCursor !== null}
      loading={loadingMore === "sessions"}
      onmore={() => loadMore("sessions")}
    />
  </section>

  <section class="card ledger-card">
    <div class="section-heading ledger-heading">
      <span class="section-icon"><Smartphone size={20} /></span>
      <div>
        <h2>{t("Devices")}</h2>
        <p class="muted small-copy">{t("Stable installation identities.")}</p>
      </div>
    </div>
    <div class="ledger-list compact-ledger">
      {#each devices as value (value.id)}
        <div class:inactive={value.revoked_at !== null} class="access-row">
          <span class="device-icon"
            >{#if value.platform === "android"}<Smartphone
                size={17}
              />{:else}<Laptop size={17} />{/if}</span
          >
          <div>
            <strong>{value.display_name}</strong><span
              >{value.account_email} · {platformLabel(value.platform)} · {when(
                value.last_seen_at,
              )}</span
            >
          </div>
          {#if value.revoked_at === null}<button
              class="icon-button danger-button"
              type="button"
              aria-label={t("Revoke device")}
              disabled={busy === `device:${value.id}`}
              onclick={() => revokeDevice(value)}><X size={15} /></button
            >{/if}
        </div>
      {/each}
    </div>
    <LoadMore
      shown={devices.length}
      total={deviceTotal}
      hasMore={deviceCursor !== null}
      loading={loadingMore === "devices"}
      onmore={() => loadMore("devices")}
    />
  </section>
</div>

<section class="card ledger-card audit-card">
  <div class="section-heading ledger-heading">
    <span class="section-icon"><History size={20} /></span>
    <div>
      <h2>{t("Identity audit")}</h2>
      <p class="muted small-copy">
        {t("Recent authentication and administration decisions.")}
      </p>
    </div>
  </div>
  <div class="audit-list">
    {#each audit as event (event.id)}
      <div class="audit-row">
        <span class="audit-dot"></span>
        <div>
          <strong>{auditActionLabel(event.action)}</strong><span
            >{actorName(event.actor_account_id)} ·
            {label(SUBJECT_TYPE_LABELS, event.subject_type)}</span
          >
        </div>
        <time datetime={event.occurred_at}>{when(event.occurred_at)}</time>
      </div>
    {/each}
  </div>
</section>

<style>
  .identity-error {
    margin-bottom: 1rem;
  }
  .identity-grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 1rem;
  }
  .create-card,
  .summary-card {
    display: grid;
    align-content: start;
    gap: 1rem;
    padding: 1.1rem;
  }
  /* Fields sit side by side when there is room; everything else spans. */
  .create-card {
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 17rem), 1fr));
    align-items: start;
  }
  .create-card > :not(.field) {
    grid-column: 1 / -1;
  }
  .create-card > .button,
  .summary-card > .button {
    justify-self: start;
  }
  .member-mode {
    justify-self: start;
    min-width: min(100%, 22rem);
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
  .section-icon,
  .device-icon {
    display: grid;
    flex: 0 0 2.5rem;
    width: 2.5rem;
    height: 2.5rem;
    place-items: center;
    border-radius: 0.72rem;
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .summary-numbers {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    border-block: 1px solid var(--line);
  }
  .member-mode {
    display: grid;
    grid-template-columns: 1fr 1fr;
    padding: 0.2rem;
    border: 1px solid var(--line);
    border-radius: 0.72rem;
    background: var(--raised);
  }
  .member-mode button {
    padding: 0.5rem 0.65rem;
    border: 0;
    border-radius: 0.55rem;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
    font: inherit;
    font-size: 0.72rem;
    font-weight: 700;
  }
  .member-mode button.active {
    background: var(--paper);
    color: var(--ink);
    box-shadow: var(--shadow-sm);
  }
  .existing-note {
    margin: 0;
    padding: 0.7rem;
    border-radius: 0.65rem;
    background: var(--raised);
  }
  .summary-numbers span {
    display: grid;
    padding: 1rem 0.6rem;
    text-align: center;
  }
  .summary-numbers span + span {
    border-left: 1px solid var(--line);
  }
  .summary-numbers strong {
    font-size: 1.5rem;
  }
  .summary-numbers small {
    color: var(--muted);
    font-size: 0.65rem;
  }
  .ledger-card {
    margin-top: 1rem;
  }
  .ledger-heading {
    padding: 1rem;
  }
  .ledger-list {
    border-top: 1px solid var(--line);
  }
  .member-row {
    display: flex;
    align-items: center;
    gap: 0.65rem;
    padding: 0.75rem 1rem;
  }
  .member-row + .member-row,
  .reset-row + .member-row {
    border-top: 1px solid var(--line);
  }
  .inactive {
    opacity: 0.55;
  }
  .avatar {
    display: grid;
    flex: 0 0 2.5rem;
    width: 2.5rem;
    height: 2.5rem;
    place-items: center;
    border-radius: 50%;
    background: var(--ink);
    color: var(--paper);
    font-size: 0.75rem;
    font-weight: 760;
  }
  .member-copy {
    display: grid;
    min-width: 0;
    flex: 1;
  }
  .member-copy strong,
  .member-copy span,
  .member-copy small {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .member-copy strong {
    font-size: 0.8rem;
  }
  .member-copy span,
  .member-copy small {
    color: var(--muted);
    font-size: 0.67rem;
  }
  .compact-select {
    width: auto;
    min-width: 8.5rem;
  }
  .reset-row {
    display: flex;
    align-items: end;
    gap: 0.6rem;
    padding: 0.85rem 1rem;
    border-top: 1px dashed var(--line);
    background: var(--raised);
  }
  .reset-row :global(.field) {
    min-width: 15rem;
    flex: 1;
  }
  .lower-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .ledger-heading {
    justify-content: flex-start;
    text-align: left;
  }
  .compact-ledger {
    max-height: 24rem;
    overflow: auto;
  }
  .access-row {
    display: flex;
    align-items: center;
    gap: 0.65rem;
    padding: 0.7rem 1rem;
  }
  .access-row + .access-row {
    border-top: 1px solid var(--line);
  }
  .access-row > div:nth-child(2) {
    display: grid;
    min-width: 0;
    flex: 1;
  }
  .access-row strong,
  .access-row span {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .access-row strong {
    font-size: 0.75rem;
  }
  .access-row span {
    color: var(--muted);
    font-size: 0.65rem;
  }
  .device-icon {
    flex-basis: 2.2rem;
    width: 2.2rem;
    height: 2.2rem;
  }
  .danger-button {
    color: var(--danger);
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
  .audit-card {
    margin-bottom: 1rem;
  }
  .audit-list {
    border-top: 1px solid var(--line);
  }
  .audit-row {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr) auto;
    align-items: center;
    gap: 0.7rem;
    padding: 0.65rem 1rem;
  }
  .audit-row + .audit-row {
    border-top: 1px solid var(--line);
  }
  .audit-dot {
    width: 0.45rem;
    height: 0.45rem;
    border-radius: 50%;
    background: var(--accent);
  }
  .audit-row > div {
    display: grid;
  }
  .audit-row strong {
    font-size: 0.73rem;
    text-transform: capitalize;
  }
  .audit-row span,
  .audit-row time {
    color: var(--muted);
    font-size: 0.64rem;
  }
  @media (max-width: 980px) {
    .identity-grid,
    .lower-grid {
      grid-template-columns: 1fr;
    }
    .member-row {
      flex-wrap: wrap;
    }
  }
  @media (max-width: 640px) {
    /* Leaves the name and role on the first line, the buttons on the next. */
    .member-copy {
      flex-basis: 11.5rem;
    }
    .reset-row {
      align-items: stretch;
      flex-direction: column;
    }
    .reset-row :global(.field) {
      min-width: 0;
      width: 100%;
    }
    .compact-select {
      width: 100%;
    }
    .audit-row {
      grid-template-columns: auto 1fr;
    }
    .audit-row time {
      grid-column: 2;
    }
  }
</style>
