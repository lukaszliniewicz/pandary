<script lang="ts">
  import Laptop from "@lucide/svelte/icons/laptop";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Smartphone from "@lucide/svelte/icons/smartphone";
  import X from "@lucide/svelte/icons/x";
  import { onMount } from "svelte";
  import { api } from "$lib/api/client";
  import { appendPage, nextPagePath } from "$lib/api/paging";
  import type {
    IdentityDevice,
    IdentityDevicePage,
    IdentitySession,
    IdentitySessionPage,
  } from "$lib/api/types";
  import LoadMore from "$lib/components/LoadMore.svelte";
  import { refreshAuth } from "$lib/stores/auth";
  import { notify } from "$lib/stores/toasts";
  import { locale, t, tc } from "$lib/i18n";

  let sessions = $state<IdentitySession[]>([]);
  let devices = $state<IdentityDevice[]>([]);
  let sessionTotal = $state(0);
  let deviceTotal = $state(0);
  let sessionCursor = $state<string | null>(null);
  let deviceCursor = $state<string | null>(null);
  let loadingMore = $state("");
  let loading = $state(true);
  let busy = $state("");
  let loadError = $state("");
  let disposed = false;
  let loadGeneration = 0;

  // The registers load when this tab is opened, not with the rest of the account.
  onMount(() => {
    void load();
    return () => {
      disposed = true;
    };
  });

  async function load(): Promise<void> {
    if (disposed) return;
    const generation = ++loadGeneration;
    const current = () => !disposed && generation === loadGeneration;
    loading = true;
    loadError = "";
    try {
      const [sessionPage, devicePage] = await Promise.all([
        api<IdentitySessionPage>("/identity/sessions"),
        api<IdentityDevicePage>("/identity/devices"),
      ]);
      if (!current()) return;
      sessions = sessionPage.items;
      sessionTotal = sessionPage.total;
      sessionCursor = sessionPage.next_cursor;
      devices = devicePage.items;
      deviceTotal = devicePage.total;
      deviceCursor = devicePage.next_cursor;
    } catch (reason) {
      if (!current()) return;
      loadError =
        reason instanceof Error
          ? reason.message
          : t("Sessions and devices could not be loaded.");
    } finally {
      if (current()) loading = false;
    }
  }

  async function loadMore(register: "sessions" | "devices"): Promise<void> {
    const cursor = register === "sessions" ? sessionCursor : deviceCursor;
    if (disposed || loadingMore || !cursor) return;
    const generation = loadGeneration;
    loadingMore = register;
    try {
      if (register === "sessions") {
        const page = await api<IdentitySessionPage>(
          nextPagePath("/identity/sessions", cursor),
        );
        if (disposed || generation !== loadGeneration) return;
        sessions = appendPage(sessions, page.items, (row) => row.id);
        sessionTotal = page.total;
        sessionCursor = page.next_cursor;
      } else {
        const page = await api<IdentityDevicePage>(
          nextPagePath("/identity/devices", cursor),
        );
        if (disposed || generation !== loadGeneration) return;
        devices = appendPage(devices, page.items, (row) => row.id);
        deviceTotal = page.total;
        deviceCursor = page.next_cursor;
      }
    } catch (reason) {
      if (!disposed)
        notify(
          reason instanceof Error
            ? reason.message
            : register === "sessions"
              ? t("More sessions could not be loaded.")
              : t("More devices could not be loaded."),
          "danger",
        );
    } finally {
      if (!disposed) loadingMore = "";
    }
  }

  async function revokeSession(value: IdentitySession): Promise<void> {
    if (disposed || busy) return;
    busy = `session:${value.id}`;
    try {
      await api<void>(`/identity/sessions/${value.id}/revoke`, {
        method: "POST",
      });
      if (value.current) {
        await refreshAuth();
        return;
      }
      if (disposed) return;
      notify(t("Session revoked."), "positive");
      await load();
    } catch (reason) {
      if (disposed) return;
      notify(
        reason instanceof Error
          ? reason.message
          : t("The session could not be revoked."),
        "danger",
      );
    } finally {
      if (!disposed) busy = "";
    }
  }

  async function revokeDevice(value: IdentityDevice): Promise<void> {
    if (disposed || busy) return;
    busy = `device:${value.id}`;
    try {
      await api<void>(`/identity/devices/${value.id}/revoke`, {
        method: "POST",
      });
      if (value.current) {
        await refreshAuth();
        return;
      }
      if (disposed) return;
      notify(
        t(
          "Device revoked. Its sessions can no longer refresh or access Pandary.",
        ),
        "positive",
      );
      await load();
    } catch (reason) {
      if (disposed) return;
      notify(
        reason instanceof Error
          ? reason.message
          : t("The device could not be revoked."),
        "danger",
      );
    } finally {
      if (!disposed) busy = "";
    }
  }

  function when(value: string | null): string {
    if (!value) return t("Never");
    return new Intl.DateTimeFormat(locale(), {
      dateStyle: "medium",
      timeStyle: "short",
    }).format(new Date(value));
  }

  function sessionExpiryLabel(value: IdentitySession): string {
    if (value.revoked_at)
      return t("Revoked {revokedAt}", {
        revokedAt: when(value.revoked_at),
      });
    if (value.client_kind === "mobile" && value.refresh_expires_at) {
      return value.active
        ? t(
            "Signed in until {refreshExpiresAt} · successful use extends this",
            { refreshExpiresAt: when(value.refresh_expires_at) },
          )
        : t("Expired {refreshExpiresAt}", {
            refreshExpiresAt: when(value.refresh_expires_at),
          });
    }
    return value.active
      ? t("Expires {expiresAt}", { expiresAt: when(value.expires_at) })
      : t("Expired {expiresAt}", { expiresAt: when(value.expires_at) });
  }

  function sessionLine(value: IdentitySession, showCurrent = true): string {
    const lastUsed = when(value.last_used_at);
    const type = sessionType(value);
    const current = showCurrent && value.current;
    if (type === "phone")
      return current
        ? t("This session · Phone / mobile app · last used {lastUsed}", {
            lastUsed,
          })
        : t("Phone / mobile app · last used {lastUsed}", { lastUsed });
    if (type === "token")
      return current
        ? t("This session · App or API token · last used {lastUsed}", {
            lastUsed,
          })
        : t("App or API token · last used {lastUsed}", { lastUsed });
    return current
      ? t("This session · Browser · last used {lastUsed}", { lastUsed })
      : t("Browser · last used {lastUsed}", { lastUsed });
  }

  function deviceLine(value: IdentityDevice): string {
    const appVersion = value.app_version || tc("version", "unknown");
    const apiVersion = value.api_version || tc("version", "unknown");
    if (value.platform === "android")
      return t("Android phone · app {appVersion} · API {apiVersion}", {
        appVersion,
        apiVersion,
      });
    if (value.platform === "web")
      return t("Browser · app {appVersion} · API {apiVersion}", {
        appVersion,
        apiVersion,
      });
    return t("App or API token · app {appVersion} · API {apiVersion}", {
      appVersion,
      apiVersion,
    });
  }

  const activeSessions = $derived(sessions.filter((value) => value.active));
  const inactiveSessions = $derived(sessions.filter((value) => !value.active));
  const activeDevices = $derived(
    devices.filter((value) => value.revoked_at === null),
  );
  const revokedDevices = $derived(
    devices.filter((value) => value.revoked_at !== null),
  );

  function sessionType(value: IdentitySession): "phone" | "token" | "browser" {
    if (value.client_kind === "web") return "browser";
    if (value.client_kind === "integration") return "token";
    const device = value.device_id
      ? devices.find((candidate) => candidate.id === value.device_id)
      : undefined;
    if (device?.platform && device.platform !== "android") return "token";
    return "phone";
  }

  function sessionTypeLabel(value: IdentitySession): string {
    const type = sessionType(value);
    if (type === "phone") return t("Phone / mobile app");
    if (type === "token") return t("App or API token");
    return t("Browser");
  }

  function sessionTitle(value: IdentitySession): string {
    const name = value.device_name?.trim();
    if (name) return name;
    return sessionTypeLabel(value);
  }
</script>

<div class="registers">
  {#if loadError}<p class="form-error" role="alert">{loadError}</p>{/if}

  <section class="card">
    <div class="section-heading">
      <span class="section-icon"><Laptop size={20} /></span>
      <div>
        <h2>{t("Sessions")}</h2>
        <p class="muted small-copy">
          {t("Every browser sign-in and mobile credential family.")}
        </p>
      </div>
      <button
        class="button small ghost"
        type="button"
        disabled={loading}
        onclick={load}>{t("Refresh")}</button
      >
    </div>
    {#if loading}
      <p class="empty-row">
        <LoaderCircle class="spin" size={16} />
        {t("Loading sessions…")}
      </p>
    {:else if activeSessions.length === 0 && inactiveSessions.length === 0}
      <p class="empty-row">{t("No sessions are recorded.")}</p>
    {:else}
      {#if activeSessions.length > 0}
        <div class="ledger-list">
          {#each activeSessions as value (value.id)}
            <div class="ledger-row">
              <span class="device-icon">
                {#if sessionType(value) === "phone"}<Smartphone
                    size={18}
                  />{:else}<Laptop size={18} />{/if}
              </span>
              <div class="ledger-copy">
                <strong>{sessionTitle(value)}</strong>
                <span>{sessionLine(value)}</span>
                <small>{sessionExpiryLabel(value)}</small>
              </div>
              <button
                class="icon-button danger-button"
                type="button"
                aria-label={value.current
                  ? t("Revoke this session")
                  : t("Revoke session")}
                title={value.current
                  ? t("Revoke this session")
                  : t("Revoke session")}
                disabled={busy !== ""}
                onclick={() => revokeSession(value)}><X size={16} /></button
              >
            </div>
          {/each}
        </div>
      {:else}
        <p class="empty-row">{t("No active sessions are recorded.")}</p>
      {/if}
      {#if inactiveSessions.length > 0}
        <details class="history-disclosure">
          <summary
            >{t("Show expired and revoked sessions ({count, number})", {
              count: inactiveSessions.length,
            })}</summary
          >
          <div class="ledger-list">
            {#each inactiveSessions as value (value.id)}
              <div class="ledger-row inactive">
                <span class="device-icon">
                  {#if sessionType(value) === "phone"}<Smartphone
                      size={18}
                    />{:else}<Laptop size={18} />{/if}
                </span>
                <div class="ledger-copy">
                  <strong>{sessionTitle(value)}</strong>
                  <span>{sessionLine(value, false)}</span>
                  <small>{sessionExpiryLabel(value)}</small>
                </div>
              </div>
            {/each}
          </div>
        </details>
      {/if}
      <LoadMore
        shown={sessions.length}
        total={sessionTotal}
        hasMore={sessionCursor !== null}
        loading={loadingMore === "sessions"}
        onmore={() => loadMore("sessions")}
      />
    {/if}
  </section>

  <section class="card">
    <div class="section-heading">
      <span class="section-icon"><Smartphone size={20} /></span>
      <div>
        <h2>{t("Registered devices")}</h2>
        <p class="muted small-copy">
          {t("Revocation is permanent for that installation identity.")}
        </p>
      </div>
    </div>
    {#if loading}
      <p class="empty-row">
        <LoaderCircle class="spin" size={16} />
        {t("Loading devices…")}
      </p>
    {:else}
      {#if activeDevices.length > 0}
        <div class="ledger-list">
          {#each activeDevices as value (value.id)}
            <div class="ledger-row">
              <span class="device-icon">
                {#if value.platform === "android"}<Smartphone
                    size={18}
                  />{:else}<Laptop size={18} />{/if}
              </span>
              <div class="ledger-copy">
                <strong
                  >{value.current
                    ? t("{name} · this device", { name: value.display_name })
                    : value.display_name}</strong
                >
                <span>{deviceLine(value)}</span>
                <small
                  >{t("Last seen {lastSeenAt}", {
                    lastSeenAt: when(value.last_seen_at),
                  })}</small
                >
              </div>
              <button
                class="icon-button danger-button"
                type="button"
                aria-label={t("Revoke device")}
                title={t("Revoke device and its sessions")}
                disabled={busy !== ""}
                onclick={() => revokeDevice(value)}><X size={16} /></button
              >
            </div>
          {/each}
        </div>
      {:else if revokedDevices.length === 0}
        <p class="empty-row">{t("No devices are registered.")}</p>
      {/if}
      {#if revokedDevices.length > 0}
        <details class="history-disclosure">
          <summary
            >{t("Show revoked devices ({count, number})", {
              count: revokedDevices.length,
            })}</summary
          >
          <div class="ledger-list">
            {#each revokedDevices as value (value.id)}
              <div class="ledger-row inactive">
                <span class="device-icon">
                  {#if value.platform === "android"}<Smartphone
                      size={18}
                    />{:else}<Laptop size={18} />{/if}
                </span>
                <div class="ledger-copy">
                  <strong
                    >{value.current
                      ? t("{name} · this device", { name: value.display_name })
                      : value.display_name}</strong
                  >
                  <span>{deviceLine(value)}</span>
                  <small
                    >{t("Revoked {revokedAt}", {
                      revokedAt: when(value.revoked_at),
                    })}</small
                  >
                </div>
              </div>
            {/each}
          </div>
        </details>
      {/if}
      <LoadMore
        shown={devices.length}
        total={deviceTotal}
        hasMore={deviceCursor !== null}
        loading={loadingMore === "devices"}
        onmore={() => loadMore("devices")}
      />
    {/if}
  </section>
</div>

<style>
  .registers {
    display: grid;
    gap: 1rem;
  }
  .registers > .form-error {
    margin: 0;
  }
  .section-heading {
    display: flex;
    align-items: center;
    justify-content: flex-start;
    gap: 0.75rem;
    margin: 0;
    padding: 1rem;
  }
  .section-heading h2,
  .section-heading p {
    margin: 0;
  }
  .section-heading .button {
    margin-left: auto;
  }
  .section-icon,
  .device-icon {
    display: grid;
    flex: 0 0 2.6rem;
    width: 2.6rem;
    height: 2.6rem;
    place-items: center;
    border-radius: 0.75rem;
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .ledger-list {
    border-top: 1px solid var(--line);
  }
  .history-disclosure {
    border-top: 1px solid var(--line);
  }
  .history-disclosure > summary {
    padding: 0.75rem 1rem;
    color: var(--muted);
    cursor: pointer;
    font-size: 0.76rem;
    font-weight: 700;
    list-style-position: inside;
  }
  .history-disclosure > summary:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  .ledger-row {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    padding: 0.8rem 1rem;
  }
  .ledger-row + .ledger-row {
    border-top: 1px solid var(--line);
  }
  .ledger-row.inactive {
    opacity: 0.55;
  }
  .ledger-copy {
    display: grid;
    min-width: 0;
    flex: 1;
  }
  .ledger-copy strong,
  .ledger-copy span,
  .ledger-copy small {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .ledger-copy strong {
    font-size: 0.8rem;
  }
  .ledger-copy span,
  .ledger-copy small {
    color: var(--muted);
    font-size: 0.68rem;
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
  .danger-button {
    color: var(--danger);
  }
</style>
