<script lang="ts">
  import {
    afterNavigate,
    beforeNavigate,
    disableScrollHandling,
    goto,
  } from "$app/navigation";
  import { browser } from "$app/environment";
  import { resolve } from "$app/paths";
  import { page } from "$app/state";
  import type { RouteId } from "$app/types";
  import Activity from "@lucide/svelte/icons/activity";
  import Boxes from "@lucide/svelte/icons/boxes";
  import Camera from "@lucide/svelte/icons/camera";
  import ChevronLeft from "@lucide/svelte/icons/chevron-left";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import ClipboardCheck from "@lucide/svelte/icons/clipboard-check";
  import CircleHelp from "@lucide/svelte/icons/circle-help";
  import KeyRound from "@lucide/svelte/icons/key-round";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import LogOut from "@lucide/svelte/icons/log-out";
  import Menu from "@lucide/svelte/icons/menu";
  import Moon from "@lucide/svelte/icons/moon";
  import Search from "@lucide/svelte/icons/search";
  import Settings from "@lucide/svelte/icons/settings";
  import Sun from "@lucide/svelte/icons/sun";
  import Trash2 from "@lucide/svelte/icons/trash-2";
  import X from "@lucide/svelte/icons/x";
  import { onMount, onDestroy, tick } from "svelte";
  import { api } from "$lib/api/client";
  import type { ReviewInbox } from "$lib/api/types";
  import {
    authenticationRedirect,
    HELP_PATH,
    RESET_PASSWORD_PATH,
    SHARED_PATH,
    isAuthenticationPath,
    returnLocation,
  } from "$lib/authNavigation";
  import PasswordChangeScreen from "$lib/components/PasswordChangeScreen.svelte";
  import BrandMark from "$lib/components/BrandMark.svelte";
  import ToastRegion from "$lib/components/ToastRegion.svelte";
  import ConfirmHost from "$lib/components/ConfirmHost.svelte";
  import WorkspaceSwitcher from "$lib/components/WorkspaceSwitcher.svelte";
  import {
    captureQueueState,
    initializeCaptureQueue,
    retryCaptureQueue,
  } from "$lib/offline/captureQueue";
  import { sessionScope } from "$lib/sessionScope";
  import {
    authState,
    initializeAuth,
    logout,
    type AuthState,
  } from "$lib/stores/auth";
  import { notify } from "$lib/stores/toasts";
  import { cycleTheme, themePreference } from "$lib/theme";
  import { t, tc } from "$lib/i18n";

  interface Props {
    children: import("svelte").Snippet;
  }

  const { children }: Props = $props();
  const THEMES: Record<string, string> = {
    system: tc("theme", "system"),
    light: t("light"),
    dark: t("dark"),
  };
  let mobileOpen = $state(false);
  let narrowViewport = $state(false);
  let menuButton = $state<HTMLButtonElement>();
  let drawerClose = $state<HTMLButtonElement>();
  // Below 900px the open navigation covers the page, so it behaves as a modal.
  // Full-window Focus has no drawer at all, so it must never leave the page inert.
  const drawerModal = $derived.by(
    () => mobileOpen && narrowViewport && !focusViewport,
  );

  $effect(() => {
    if (typeof window.matchMedia !== "function") return;
    const query = window.matchMedia("(max-width: 900px)");
    const update = () => {
      narrowViewport = query.matches;
      // Widened past the drawer layout, the drawer is simply the sidebar.
      if (!query.matches) mobileOpen = false;
    };
    update();
    query.addEventListener?.("change", update);
    return () => query.removeEventListener?.("change", update);
  });

  function openDrawer(): void {
    mobileOpen = true;
    void tick().then(() => drawerClose?.focus());
  }

  /** Closes the drawer; focus goes back to the menu button unless a link moved it. */
  function closeDrawer(returnFocus = true): void {
    if (!mobileOpen) return;
    mobileOpen = false;
    if (returnFocus) void tick().then(() => menuButton?.focus());
  }

  function drawerKeydown(event: KeyboardEvent): void {
    if (!drawerModal || event.key !== "Escape" || event.defaultPrevented)
      return;
    event.preventDefault();
    closeDrawer();
  }
  let collapsed = $state(false);
  let serverOnline = $state(false);
  let reviewCount = $state(0);
  let redirecting = $state(false);
  let appColumn = $state<HTMLDivElement>();
  let identity = $state("");
  let generation = 0;
  let redirectRead = 0;
  let scrollRead = 0;
  let pollEpoch = 0;
  let pollTimer: ReturnType<typeof setTimeout> | undefined;
  let disposed = false;
  function stopPollTimer(): void {
    if (pollTimer !== undefined) clearTimeout(pollTimer);
    pollTimer = undefined;
  }
  function sessionIdentity(state: AuthState): string {
    if (state.status !== "authenticated")
      return JSON.stringify([state.status, state.bootstrapped]);
    return JSON.stringify([
      state.status,
      ...sessionScope(state.session),
      state.session.account.must_change_password,
    ]);
  }
  const unsubscribe = authState.subscribe((state) => {
    const next = sessionIdentity(state);
    if (next === identity) return;
    identity = next;
    generation += 1;
    redirectRead += 1;
    scrollRead += 1;
    pollEpoch += 1;
    stopPollTimer();
    serverOnline = false;
    reviewCount = 0;
    redirecting = false;
    mobileOpen = false;
  });
  function current(g: number, id: string): boolean {
    return !disposed && generation === g && identity === id;
  }
  onDestroy(() => {
    disposed = true;
    generation += 1;
    redirectRead += 1;
    scrollRead += 1;
    pollEpoch += 1;
    stopPollTimer();
    unsubscribe();
  });
  // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Nonreactive scroll restoration cache; the DOM position is restored by navigation handlers.
  const appScrollPositions = new Map<string, number>();
  const focusViewport = $derived.by(() => {
    // SvelteKit shallow replaceState updates page.state, but leaves page.url unchanged.
    // Track both navigation signals; the current URL remains the viewport authority.
    void page.state;
    const navigationUrl = page.url;
    const url = browser ? new URL(window.location.href) : navigationUrl;
    return (
      url.pathname === "/review" &&
      url.searchParams.get("queue") === "captures" &&
      url.searchParams.get("focus") === "1" &&
      url.searchParams.get("focus_viewport") === "1"
    );
  });

  const navigation = [
    { href: "/capture", label: t("Capture"), icon: Camera },
    { href: "/catalogue", label: t("Find"), icon: Search },
    { href: "/places", label: t("Places"), icon: Boxes },
    { href: "/review", label: t("Review"), icon: ClipboardCheck },
    {
      href: "/activity",
      label: t("Activity"),
      icon: Activity,
      adminOnly: false,
    },
    {
      href: "/settings",
      label: t("Settings"),
      icon: Settings,
      adminOnly: true,
    },
    { href: "/help", label: t("Help"), icon: CircleHelp },
  ] satisfies Array<{
    href: RouteId;
    label: string;
    icon: typeof Camera;
    adminOnly?: boolean;
  }>;

  function scrollLocation(url: URL): string {
    return `${url.pathname}${url.search}${url.hash}`;
  }

  function rememberAppScroll(url: URL, top: number): void {
    const key = scrollLocation(url);
    appScrollPositions.delete(key);
    appScrollPositions.set(key, top);
    if (appScrollPositions.size > 50) {
      const oldest = appScrollPositions.keys().next().value;
      if (oldest) appScrollPositions.delete(oldest);
    }
  }

  // The column is left where it is until the next page has rendered, so a
  // page snapshot taken on the way out still sees its own scroll position.
  beforeNavigate(({ from, type }) => {
    if (appColumn && from?.url) {
      // A page may keep its state in the address with the native History API
      // (Find does), which the router's copy of the URL does not see. Until
      // the browser itself moves (popstate), the address bar names the entry
      // being left, and so the key a later Back will restore.
      const leaving =
        type === "popstate" ? from.url : new URL(window.location.href);
      rememberAppScroll(leaving, appColumn.scrollTop);
    }
  });

  afterNavigate(({ to, type }) => {
    // Back, Forward and shortcuts leave the drawer's page as surely as its links.
    mobileOpen = false;
    if (
      !appColumn ||
      !to?.url ||
      window.matchMedia("(max-width: 900px)").matches
    ) {
      return;
    }
    disableScrollHandling();
    const destination = to.url;
    const g = generation,
      id = identity,
      request = ++scrollRead;
    if (type !== "popstate" && !destination.hash) {
      // A new page starts at the top straight away, before it is painted.
      appColumn.scrollTo({ top: 0, left: 0, behavior: "instant" });
      return;
    }
    const top =
      type === "popstate"
        ? (appScrollPositions.get(scrollLocation(destination)) ?? 0)
        : 0;
    requestAnimationFrame(() => {
      if (
        !appColumn ||
        !current(g, id) ||
        request !== scrollRead ||
        returnLocation(page.url) !== returnLocation(destination)
      )
        return;
      if (destination.hash) {
        let fragment: string;
        try {
          fragment = decodeURIComponent(destination.hash.slice(1));
        } catch {
          fragment = destination.hash.slice(1);
        }
        const target = document.getElementById(fragment);
        if (target) {
          target.scrollIntoView();
          return;
        }
      }
      appColumn.scrollTo({ top, left: 0, behavior: "instant" });
    });
  });

  onMount(() => {
    collapsed = localStorage.getItem("pandary-sidebar") === "collapsed";
    initializeAuth();
    const keyboard = (event: KeyboardEvent) => {
      const target = event.target;
      const editingText =
        target instanceof HTMLElement &&
        target.matches("input, textarea, select, [contenteditable]");
      if (
        $authState.status === "authenticated" &&
        !isAuthenticationPath(page.url.pathname) &&
        event.key === "/" &&
        !editingText
      ) {
        event.preventDefault();
        // The search box cannot take focus while the drawer covers the page.
        closeDrawer(false);
        void activateCatalogueSearch();
      }
    };
    window.addEventListener("keydown", keyboard);
    return () => window.removeEventListener("keydown", keyboard);
  });

  $effect(() => redirectFor($authState, page.url, identity));
  function redirectFor(state: AuthState, url: URL, id: string): void {
    const request = ++redirectRead,
      g = generation;
    const navigationState =
      state.status === "authenticated"
        ? {
            status: state.status,
            mustChangePassword: state.session.account.must_change_password,
          }
        : state.status === "anonymous"
          ? { status: state.status, bootstrapped: state.bootstrapped }
          : { status: state.status };
    const target = authenticationRedirect(navigationState, url);
    if (!target || target === returnLocation(url)) {
      redirecting = false;
      return;
    }
    redirecting = true;
    // authNavigation already rejects external/authentication return URLs.
    void goto(resolve(...([target] as Parameters<typeof resolve>)), {
      replaceState: true,
    })
      .catch((error) => {
        if (current(g, id) && request === redirectRead)
          notify(
            error instanceof Error
              ? error.message
              : t("Could not open the sign-in page"),
            "danger",
          );
      })
      .finally(() => {
        if (current(g, id) && request === redirectRead) redirecting = false;
      });
  }

  $effect(() => startPolling(identity, $authState));
  function startPolling(
    id: string,
    state: AuthState,
  ): (() => void) | undefined {
    if (state.status !== "authenticated" || disposed) return;
    const cleanupQueue = initializeCaptureQueue(state.session.workspace_id);
    const g = generation,
      epoch = ++pollEpoch;
    let cancelled = false;
    let polling = false;
    const owns = () => !cancelled && current(g, id) && epoch === pollEpoch;
    // A hidden tab stops polling and catches up as soon as it is shown again.
    const hidden = () => document.visibilityState === "hidden";
    async function poll(): Promise<void> {
      if (!owns() || polling) return;
      polling = true;
      try {
        await api("/health");
        if (!owns()) return;
        serverOnline = true;
        const inbox = await api<ReviewInbox>("/review?limit=1");
        if (owns())
          reviewCount =
            inbox.affected_record_count + (inbox.ready_request_count ?? 0);
      } catch {
        if (owns()) serverOnline = false;
      } finally {
        polling = false;
        if (owns() && !hidden())
          pollTimer = setTimeout(() => {
            pollTimer = undefined;
            void poll();
          }, 15_000);
      }
    }
    function onVisibility(): void {
      if (!hidden() && pollTimer === undefined) void poll();
    }
    document.addEventListener("visibilitychange", onVisibility);
    void poll();
    return () => {
      cancelled = true;
      document.removeEventListener("visibilitychange", onVisibility);
      if (epoch === pollEpoch) {
        pollEpoch += 1;
        stopPollTimer();
      }
      cleanupQueue();
    };
  }

  function toggleSidebar(): void {
    collapsed = !collapsed;
    localStorage.setItem(
      "pandary-sidebar",
      collapsed ? "collapsed" : "expanded",
    );
  }

  const FIND_PATH = "/catalogue";
  const TRASH_PATH = "/catalogue/deleted";

  function isActive(href: string): boolean {
    // Trash sits under the catalogue's URLs but has its own link.
    if (page.url.pathname.startsWith(TRASH_PATH)) return href === TRASH_PATH;
    return (
      page.url.pathname === href || page.url.pathname.startsWith(href + "/")
    );
  }

  async function activateCatalogueSearch(): Promise<void> {
    if (disposed || $authState.status !== "authenticated") return;
    const g = generation,
      id = identity,
      location = returnLocation(page.url);
    try {
      if (page.url.pathname === FIND_PATH) {
        await tick();
        if (current(g, id) && returnLocation(page.url) === location)
          document.getElementById("catalogue-search-input")?.focus();
        return;
      }
      await goto(resolve("/catalogue?focus=1"));
    } catch (error) {
      if (current(g, id))
        notify(
          error instanceof Error
            ? error.message
            : t("Could not open catalogue search"),
          "danger",
        );
    }
  }

  async function signOut(): Promise<void> {
    const g = generation,
      id = identity;
    try {
      await logout();
    } catch (error) {
      if (!current(g, id)) return;
      notify(
        error instanceof Error ? error.message : t("Could not sign out"),
        "danger",
      );
    }
  }

  function initials(): string {
    if ($authState.status !== "authenticated") return "P";
    const account = $authState.session.account;
    const source = account.display_name || account.email;
    return source
      .split(/[\s@._-]+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((part) => part[0]?.toUpperCase())
      .join("");
  }
</script>

<svelte:head>
  <title>{t("Pandary — a directory for physical things")}</title>
  <meta
    name="description"
    content={t(
      "Capture physical things quickly, put them anywhere, and find them later.",
    )}
  />
</svelte:head>

{#if page.url.pathname === SHARED_PATH}
  <!-- Open to everybody, so it waits for no sign-in and shows nothing of one. -->
  {@render children()}
{:else if $authState.status === "loading" || redirecting}
  <main class="app-loading" aria-label={t("Opening Pandary")}>
    <BrandMark />
    <LoaderCircle class="spin" size={20} />
  </main>
{:else if page.url.pathname === RESET_PASSWORD_PATH}
  <!-- The same page for everybody: the link may be opened while signed in. -->
  {@render children()}
{:else if $authState.status === "anonymous"}
  {#if page.url.pathname === HELP_PATH || page.url.pathname === ($authState.bootstrapped ? "/login" : "/setup")}
    {@render children()}
  {:else}
    <main class="app-loading" aria-label={t("Opening sign in")}>
      <BrandMark />
      <LoaderCircle class="spin" size={20} />
    </main>
  {/if}
{:else if $authState.session.account.must_change_password}
  <PasswordChangeScreen />
{:else if isAuthenticationPath(page.url.pathname)}
  <main class="app-loading" aria-label={t("Opening Pandary")}>
    <BrandMark />
    <LoaderCircle class="spin" size={20} />
  </main>
{:else}
  <div
    class:sidebar-collapsed={collapsed}
    class:focus-viewport-shell={focusViewport}
    class="app-frame"
  >
    {#if !focusViewport}
      <aside
        class:open={mobileOpen}
        class="sidebar"
        aria-label={t("Primary navigation")}
      >
        <div class="brand-row">
          <a
            class="brand"
            href={resolve("/")}
            aria-label={t("Pandary {name} home", {
              name: $authState.session.workspace.name,
            })}
            onclick={() => (mobileOpen = false)}
          >
            <BrandMark />
            <!-- The space keeps the two words apart for assistive tech. -->
            <span class="brand-copy"
              ><strong>Pandary</strong>
              <small>{$authState.session.workspace.name}</small></span
            >
          </a>
          <button
            class="icon-button mobile-close"
            type="button"
            aria-label={t("Close navigation")}
            bind:this={drawerClose}
            onclick={() => closeDrawer()}><X size={19} /></button
          >
        </div>

        <WorkspaceSwitcher />

        <nav class="nav-list">
          {#each navigation as item (item.href)}
            {#if !item.adminOnly || $authState.session.role !== "member"}
              {@const Icon = item.icon}
              <a
                class:active={isActive(item.href)}
                class="nav-link"
                href={resolve(item.href)}
                title={collapsed ? item.label : undefined}
                onclick={() => (mobileOpen = false)}
              >
                <Icon size={19} strokeWidth={1.9} />
                <span class="nav-label">{item.label}</span>
                {#if item.href === "/review" && reviewCount > 0}<span
                    class="nav-badge"
                    >{reviewCount > 99 ? "99+" : reviewCount}</span
                  >{/if}
              </a>
            {/if}
          {/each}
        </nav>

        <div class="sidebar-footer">
          <button
            class="sync-summary sync-button"
            type="button"
            title={t("Retry queued captures")}
            onclick={() => retryCaptureQueue()}
          >
            <span class:online={serverOnline} class="status-dot"></span>
            <span class="nav-label">
              <strong>
                {$captureQueueState.draining
                  ? t("Sending captures…")
                  : $captureQueueState.queued
                    ? t("{queued, number} saved locally", {
                        queued: $captureQueueState.queued,
                      })
                    : t("All caught up")}
              </strong>
              <small
                >{serverOnline
                  ? t("Server connected")
                  : t("Waiting for server")}</small
              >
            </span>
          </button>
          <a
            class:active={isActive(TRASH_PATH)}
            class="account-quick-link trash-link"
            href={resolve(TRASH_PATH)}
            title={collapsed ? t("Trash") : undefined}
            aria-current={isActive(TRASH_PATH) ? "page" : undefined}
            onclick={() => (mobileOpen = false)}
          >
            <Trash2 size={17} />
            <span class="nav-label"><strong>{t("Trash")}</strong></span>
          </a>
          <a
            class:active={isActive("/account")}
            class="account-quick-link"
            href={resolve("/account")}
            title={collapsed ? t("Account & access") : undefined}
            aria-current={isActive("/account") ? "page" : undefined}
            onclick={() => (mobileOpen = false)}
          >
            <KeyRound size={17} />
            <span class="nav-label">
              <strong>{t("Account & access")}</strong>
              <small>{t("Phones, MCP and sessions")}</small>
            </span>
          </a>
          <button class="collapse-button" type="button" onclick={toggleSidebar}>
            {#if collapsed}<ChevronRight size={17} /><span
                class="visually-hidden">{t("Expand navigation")}</span
              >
            {:else}<ChevronLeft size={17} /><span>{t("Collapse")}</span>{/if}
          </button>
        </div>
      </aside>

      {#if mobileOpen}<button
          class="scrim"
          type="button"
          aria-label={t("Close navigation")}
          tabindex="-1"
          onclick={() => closeDrawer()}
        ></button>{/if}
    {/if}

    <div class="app-column" bind:this={appColumn} inert={drawerModal}>
      {#if !focusViewport}<header class="topbar">
          <button
            class="icon-button menu-button"
            type="button"
            aria-label={t("Open navigation")}
            aria-expanded={mobileOpen}
            bind:this={menuButton}
            onclick={openDrawer}><Menu size={21} /></button
          >
          <!-- Find has the real search box; a second one above it only confuses. -->
          {#if page.url.pathname !== FIND_PATH}<button
              class="command-search"
              type="button"
              aria-label={t("Search your things")}
              onclick={() => void activateCatalogueSearch()}
              ><Search size={17} /><span aria-hidden="true"
                >{t("Search your things")}</span
              ><kbd aria-hidden="true">/</kbd></button
            >{/if}
          <div class="topbar-actions">
            <span class="connection-label"
              ><span class:online={serverOnline} class="status-dot"></span>
              {serverOnline ? t("Online") : t("Offline")}</span
            >
            <button
              class="icon-button"
              type="button"
              aria-label={t("Change colour theme")}
              title={t("Theme: {theme}", {
                theme: THEMES[$themePreference] ?? $themePreference,
              })}
              onclick={() => cycleTheme($themePreference)}
            >
              {#if $themePreference === "dark"}<Moon size={18} />{:else}<Sun
                  size={18}
                />{/if}
            </button>
            <a
              class="avatar"
              href={resolve("/account")}
              title={$authState.session.account.email}
              ><span aria-hidden="true">{initials()}</span><span
                class="visually-hidden">{t("Account and device settings")}</span
              ></a
            >
            <button
              class="icon-button signout-button"
              type="button"
              aria-label={t("Sign out")}
              title={t("Sign out")}
              onclick={signOut}><LogOut size={17} /></button
            >
          </div>
        </header>{/if}
      <main class:focus-viewport-content={focusViewport} class="main-content">
        {#key $authState.session.workspace_id}{@render children()}{/key}
      </main>
    </div>
  </div>
{/if}

<svelte:window onkeydown={drawerKeydown} />

<ToastRegion />
<ConfirmHost />

<style>
  .app-loading {
    display: flex;
    min-height: 100vh;
    align-items: center;
    justify-content: center;
    gap: 0.8rem;
    color: var(--muted);
  }
  .sync-button {
    width: 100%;
    border: 0;
    background: transparent;
    color: inherit;
    cursor: pointer;
    text-align: left;
  }
  .sync-button:hover {
    background: var(--raised);
    border-radius: 0.65rem;
  }
  .account-quick-link {
    display: flex;
    min-height: 2.5rem;
    align-items: center;
    gap: 0.75rem;
    padding: 0 0.7rem;
    border-radius: 0.65rem;
    color: var(--muted);
    font-size: 0.78rem;
    font-weight: 650;
  }
  .account-quick-link:hover {
    background: var(--raised);
    color: var(--accent-ink);
  }
  .account-quick-link.active {
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .sidebar-footer {
    gap: 0.2rem;
  }
  .sidebar-footer .collapse-button {
    margin-top: 0.5rem;
  }
  .account-quick-link .nav-label {
    display: grid;
    gap: 0.1rem;
  }
  .sync-summary .status-dot {
    margin-inline: 0.28rem;
  }
  .account-quick-link small {
    color: var(--muted);
    font-size: 0.68rem;
    font-weight: 500;
  }
  .sidebar-collapsed .account-quick-link {
    justify-content: center;
    padding-inline: 0;
  }
  .sidebar-collapsed .account-quick-link .nav-label {
    display: none;
  }
  @media (max-width: 900px) {
    .sidebar-collapsed .account-quick-link {
      justify-content: flex-start;
      padding-inline: 0.7rem;
    }
    .sidebar-collapsed .account-quick-link .nav-label {
      display: grid;
    }
  }
  .signout-button {
    width: 2.2rem;
    height: 2.2rem;
  }
  .focus-viewport-content {
    width: 100%;
    max-width: none;
    min-height: 100dvh;
    margin: 0;
    overflow-x: hidden;
    padding: 0;
  }
  .app-frame.focus-viewport-shell {
    grid-template-columns: minmax(0, 1fr);
  }
  :global(.spin) {
    animation: spin 850ms linear infinite;
  }
  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }
  @media (max-width: 680px) {
    .signout-button {
      display: none;
    }
  }
</style>
