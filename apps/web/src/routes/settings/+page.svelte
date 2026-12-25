<script lang="ts">
  import { resolve } from "$app/paths";
  import { goto } from "$app/navigation";
  import { page } from "$app/state";
  import ArrowDownUp from "@lucide/svelte/icons/arrow-down-up";
  import Bot from "@lucide/svelte/icons/bot";
  import BookOpen from "@lucide/svelte/icons/book-open";
  import Database from "@lucide/svelte/icons/database";
  import ExternalLink from "@lucide/svelte/icons/external-link";
  import FolderTree from "@lucide/svelte/icons/folder-tree";
  import KeyRound from "@lucide/svelte/icons/key-round";
  import Laptop from "@lucide/svelte/icons/laptop";
  import ListFilter from "@lucide/svelte/icons/list-filter";
  import LogOut from "@lucide/svelte/icons/log-out";
  import Moon from "@lucide/svelte/icons/moon";
  import Palette from "@lucide/svelte/icons/palette";
  import Plug from "@lucide/svelte/icons/plug";
  import Printer from "@lucide/svelte/icons/printer";
  import Search from "@lucide/svelte/icons/search";
  import Server from "@lucide/svelte/icons/server";
  import Sun from "@lucide/svelte/icons/sun";
  import UserRound from "@lucide/svelte/icons/user-round";
  import UsersRound from "@lucide/svelte/icons/users-round";
  import { onMount } from "svelte";
  import { api } from "$lib/api/client";
  import PageHeader from "$lib/components/PageHeader.svelte";
  import ProcessingSettings from "$lib/components/settings/ProcessingSettings.svelte";
  import TranscriptionSettings from "$lib/components/settings/TranscriptionSettings.svelte";
  import AttributeSettings from "$lib/components/settings/AttributeSettings.svelte";
  import EmbeddingSettings from "$lib/components/settings/EmbeddingSettings.svelte";
  import IdentitySettings from "$lib/components/settings/IdentitySettings.svelte";
  import ShareLinks from "$lib/components/sharing/ShareLinks.svelte";
  import WorkspaceSettings from "$lib/components/settings/WorkspaceSettings.svelte";
  import PrinterSettings from "$lib/components/settings/PrinterSettings.svelte";
  import ProviderSettings from "$lib/components/settings/ProviderSettings.svelte";
  import ToolSettings from "$lib/components/settings/ToolSettings.svelte";
  import CategorySettings from "$lib/components/settings/CategorySettings.svelte";
  import CodeSettings from "$lib/components/settings/CodeSettings.svelte";
  import WorkspaceExport from "$lib/components/settings/WorkspaceExport.svelte";
  import RecordsImport from "$lib/components/settings/RecordsImport.svelte";
  import { authState, logout } from "$lib/stores/auth";
  import { notify } from "$lib/stores/toasts";
  import { setTheme, themePreference, type ThemePreference } from "$lib/theme";
  import { t, tc } from "$lib/i18n";

  let disposed = false;
  let serviceMeta: {
    name: string;
    descriptor: string;
    api_version: string;
    python_target: string;
  } | null = $state(null);
  let readiness: { status: string; checks: Record<string, string> } | null =
    $state(null);
  let tabList: HTMLElement | undefined = $state();
  let tabDrag: {
    pointerId: number;
    startX: number;
    startScrollLeft: number;
    moved: boolean;
  } | null = $state(null);
  let suppressNextPointerTabClick = false;
  let hasLeftTabOverflow = $state(false);
  let hasRightTabOverflow = $state(false);

  const tabs = [
    { id: "Models", label: t("Models"), icon: Bot },
    { id: "Search", label: tc("settings", "Search"), icon: Search },
    { id: "Properties", label: t("Properties"), icon: ListFilter },
    { id: "Categories", label: t("Categories"), icon: FolderTree },
    { id: "Tools & sources", label: t("Tools & sources"), icon: BookOpen },
    { id: "Processing", label: t("Processing"), icon: Database },
    { id: "Labels & printers", label: t("Labels & printers"), icon: Printer },
    { id: "Import & export", label: t("Import & export"), icon: ArrowDownUp },
    { id: "People & access", label: t("People & access"), icon: UsersRound },
    { id: "Appearance", label: t("Appearance"), icon: Palette },
    { id: "Account", label: t("Account"), icon: UserRound },
  ];
  const themes: { value: ThemePreference; label: string; icon: typeof Sun }[] =
    [
      { value: "system", label: t("System"), icon: Palette },
      { value: "light", label: t("Light"), icon: Sun },
      { value: "dark", label: t("Dark"), icon: Moon },
    ];
  const READINESS_STATUS_LABELS: Record<string, string> = {
    ready: t("ready"),
    not_ready: t("not ready"),
  };
  const CHECK_LABELS: Record<string, string> = {
    database: t("database"),
    migration: t("migration"),
    media: t("media"),
    security: t("security"),
  };
  const CHECK_STATUS_LABELS: Record<string, string> = {
    ok: t("ok"),
    failed: t("failed"),
  };

  const visibleTabs = $derived(
    $authState.status === "authenticated" &&
      $authState.session.role === "member"
      ? tabs.filter((tab) => tab.id === "Categories")
      : tabs,
  );

  // The address names the tab, so an in-app link to another tab (such as
  // "Open model settings") switches it, and Back and Forward agree with it.
  const activeTab = $derived(
    visibleTabs.find((tab) => tab.id === page.url.searchParams.get("tab"))
      ?.id ?? visibleTabs[0]!.id,
  );

  $effect(() => {
    if (
      $authState.status === "authenticated" &&
      $authState.session.role === "member" &&
      page.url.searchParams.get("tab") !== "Categories"
    ) {
      void goto(resolve("/account"), { replaceState: true });
    }
  });

  $effect(() => {
    scrollActiveTabIntoView(activeTab);
  });

  onMount(() => {
    updateTabOverflow();
    const resizeObserver =
      typeof ResizeObserver === "undefined"
        ? undefined
        : new ResizeObserver(updateTabOverflow);
    if (tabList) resizeObserver?.observe(tabList);
    window.addEventListener("resize", updateTabOverflow);
    void Promise.all([
      api<typeof serviceMeta>("/meta").then((value) => {
        if (!disposed) serviceMeta = value;
      }),
      api<typeof readiness>("/ready").then((value) => {
        if (!disposed) readiness = value;
      }),
    ]).catch(() => undefined);

    return () => {
      disposed = true;
      if (tabDrag) releaseTabPointer(tabDrag.pointerId);
      tabDrag = null;
      resizeObserver?.disconnect();
      window.removeEventListener("resize", updateTabOverflow);
    };
  });

  function updateTabOverflow(): void {
    if (!tabList) return;
    const maxScrollLeft = tabList.scrollWidth - tabList.clientWidth;
    hasLeftTabOverflow = tabList.scrollLeft > 1;
    hasRightTabOverflow =
      maxScrollLeft > 1 && tabList.scrollLeft < maxScrollLeft - 1;
  }

  function scrollActiveTabIntoView(label: string): void {
    if (!tabList) return;
    const activeButton = Array.from(
      tabList.querySelectorAll<HTMLButtonElement>("button"),
    ).find((button) => button.dataset.settingsTab === label);
    activeButton?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    updateTabOverflow();
  }

  function chooseTab(label: string, event: MouseEvent): void {
    if (event.detail > 0 && suppressNextPointerTabClick) {
      suppressNextPointerTabClick = false;
      return;
    }
    if (label === activeTab) return;
    void goto(resolve(`/settings?tab=${encodeURIComponent(label)}`), {
      replaceState: true,
      noScroll: true,
      keepFocus: true,
    });
  }

  function beginTabDrag(event: PointerEvent): void {
    suppressNextPointerTabClick = false;
    if (
      !tabList ||
      event.button !== 0 ||
      !["mouse", "pen"].includes(event.pointerType)
    )
      return;
    tabDrag = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startScrollLeft: tabList.scrollLeft,
      moved: false,
    };
  }

  function dragTabs(event: PointerEvent): void {
    if (!tabList || !tabDrag || event.pointerId !== tabDrag.pointerId) return;
    const distance = event.clientX - tabDrag.startX;
    if (!tabDrag.moved) {
      if (Math.abs(distance) <= 4) return;
      tabDrag.moved = true;
      tabList.setPointerCapture?.(event.pointerId);
    }
    event.preventDefault();
    tabList.scrollLeft = tabDrag.startScrollLeft - distance;
    updateTabOverflow();
  }

  function releaseTabPointer(pointerId: number): void {
    if (tabList?.hasPointerCapture?.(pointerId)) {
      tabList.releasePointerCapture?.(pointerId);
    }
  }

  function finishTabDrag(event: PointerEvent, suppressClick: boolean): void {
    if (!tabDrag || event.pointerId !== tabDrag.pointerId) return;
    const drag = tabDrag;
    tabDrag = null;
    releaseTabPointer(drag.pointerId);
    suppressNextPointerTabClick = suppressClick && drag.moved;
  }

  function endTabDrag(event: PointerEvent): void {
    finishTabDrag(event, true);
  }

  function cancelTabDrag(event: PointerEvent): void {
    finishTabDrag(event, false);
  }

  async function signOut(): Promise<void> {
    try {
      await logout();
    } catch (error) {
      notify(
        error instanceof Error ? error.message : t("Could not sign out"),
        "danger",
      );
    }
  }
</script>

<PageHeader title={t("Settings")} />

<div
  class="settings-tabs-shell"
  class:fade-left={hasLeftTabOverflow}
  class:fade-right={hasRightTabOverflow}
>
  <nav
    bind:this={tabList}
    class:dragging={tabDrag?.moved}
    class="tabs settings-tabs"
    aria-label={t("Settings sections")}
    style="touch-action: pan-x"
    onpointerdown={beginTabDrag}
    onpointermove={dragTabs}
    onpointerup={endTabDrag}
    onpointercancel={cancelTabDrag}
    onlostpointercapture={cancelTabDrag}
    onscroll={updateTabOverflow}
  >
    {#each visibleTabs as tab (tab.id)}
      {@const Icon = tab.icon}
      <button
        aria-current={activeTab === tab.id ? "page" : undefined}
        class:active={activeTab === tab.id}
        class="tab"
        data-settings-tab={tab.id}
        type="button"
        onclick={(event) => chooseTab(tab.id, event)}
        ><Icon size={16} /> {tab.label}</button
      >
    {/each}
  </nav>
</div>

{#if activeTab === "Models"}
  <ProviderSettings />
{:else if activeTab === "Search"}
  <EmbeddingSettings />
{:else if activeTab === "Properties"}
  <AttributeSettings />
{:else if activeTab === "Categories"}
  <CategorySettings />
{:else if activeTab === "Tools & sources"}
  <ToolSettings />
{:else if activeTab === "Processing"}
  <TranscriptionSettings />
  <ProcessingSettings />
{:else if activeTab === "Labels & printers"}
  <PrinterSettings />
  <CodeSettings />
{:else if activeTab === "Import & export"}
  <WorkspaceExport />
  <RecordsImport />
{:else if activeTab === "People & access"}
  <WorkspaceSettings />
  <IdentitySettings />
  <ShareLinks canStop />
{:else if activeTab === "Appearance"}
  <section class="card">
    <div class="settings-section">
      <h2>{t("Colour theme")}</h2>
      <p class="muted small-copy">
        {t("Pandary follows the system unless you choose otherwise.")}
      </p>
    </div>
    <div class="settings-section">
      <div class="theme-grid">
        {#each themes as theme (theme.value)}{@const Icon = theme.icon}<button
            class:selected={$themePreference === theme.value}
            class="theme-choice"
            type="button"
            onclick={() => setTheme(theme.value)}
            ><span
              class:dark-preview={theme.value === "dark"}
              class="theme-preview"
              ><span></span><span></span><span></span></span
            ><span><Icon size={16} /> {theme.label}</span></button
          >{/each}
      </div>
    </div>
    <div class="settings-section">
      <div class="settings-row">
        <div class="settings-copy">
          <strong>{t("Internal design fixture")}</strong>
          <p>
            {t(
              "Review component density, semantic states, and both themes with representative data.",
            )}
          </p>
        </div>
        <a class="button small" href={resolve("/design")}
          >{t("Open fixture")} <ExternalLink size={14} /></a
        >
      </div>
    </div>
  </section>
{:else}
  <div class="two-column account-grid">
    <section class="card">
      <div class="settings-section">
        <h2>{t("Signed-in account")}</h2>
        <p class="muted small-copy">
          {t("This browser uses a secure server session.")}
        </p>
      </div>
      {#if $authState.status === "authenticated"}<div
          class="settings-section account-detail"
        >
          <span class="account-avatar"
            >{($authState.session.account.display_name ||
              $authState.session.account.email)[0]?.toUpperCase()}</span
          >
          <div>
            <strong
              >{$authState.session.account.display_name ||
                t("Pandary user")}</strong
            >
            <p>{$authState.session.account.email}</p>
            <small
              >{t("Workspace: {name} · {slug}", {
                name: $authState.session.workspace.name,
                slug: $authState.session.workspace.slug,
              })}</small
            >
          </div>
        </div>
        <div class="settings-section">
          <button class="button" type="button" onclick={signOut}
            ><LogOut size={16} /> {t("Sign out on this browser")}</button
          >
        </div>{/if}
      <nav class="settings-section access-links" aria-label={t("Your access")}>
        <a href={resolve("/account")}
          ><KeyRound size={16} /> {t("Password and phones")}</a
        >
        <a href={resolve("/account?tab=integrations")}
          ><Plug size={16} /> {t("MCP & integrations")}</a
        >
        <a href={resolve("/account?tab=sessions")}
          ><Laptop size={16} /> {t("Sessions & devices")}</a
        >
      </nav>
    </section>
    <section class="card">
      <div class="settings-section">
        <h2>{t("Server")}</h2>
        <p class="muted small-copy">
          {t("Runtime and storage readiness for this Pandary installation.")}
        </p>
      </div>
      <div class="settings-section server-detail">
        <span class="server-icon"><Server size={20} /></span>
        <div>
          <strong>{serviceMeta?.name || "Pandary"}</strong>
          <p>
            {serviceMeta?.descriptor || t("A directory for physical things")}
          </p>
          <small
            >{t("API {apiVersion} · Python {pythonVersion}", {
              apiVersion: serviceMeta?.api_version || "v1",
              pythonVersion: serviceMeta?.python_target || "3.14",
            })}</small
          >
        </div>
        <span class:positive={readiness?.status === "ready"} class="status-pill"
          >{readiness
            ? (READINESS_STATUS_LABELS[readiness.status] ?? readiness.status)
            : t("checking")}</span
        >
      </div>
      {#if readiness}<div class="readiness-list">
          {#each Object.entries(readiness.checks) as [check, status] (check)}<span
              ><b>{CHECK_LABELS[check] ?? check}</b><small
                class:positive={status === "ok"}
                >{CHECK_STATUS_LABELS[status] ?? status}</small
              ></span
            >{/each}
        </div>{/if}
    </section>
  </div>
{/if}

<style>
  .settings-tabs-shell {
    position: relative;
    margin-bottom: 1rem;
    overflow: hidden;
  }
  .settings-tabs {
    margin-bottom: 0;
    padding-bottom: 0.25rem;
    scrollbar-width: none;
    cursor: grab;
  }
  .settings-tabs::-webkit-scrollbar {
    display: none;
  }
  .settings-tabs.dragging {
    cursor: grabbing;
    user-select: none;
  }
  /* Where the strip scrolls, its cut-off edge fades out rather than hiding
     a label under an arrow. */
  .settings-tabs-shell {
    --fade-left: 0rem;
    --fade-right: 0rem;
  }
  .settings-tabs-shell.fade-left {
    --fade-left: 2.5rem;
  }
  .settings-tabs-shell.fade-right {
    --fade-right: 2.5rem;
  }
  .settings-tabs {
    mask-image: linear-gradient(
      to right,
      transparent 0,
      #000 var(--fade-left),
      #000 calc(100% - var(--fade-right)),
      transparent 100%
    );
  }
  /* With room to spare, every section stays in view on one or two rows. */
  @media (min-width: 901px) {
    .settings-tabs {
      flex-wrap: wrap;
      overflow: visible;
      cursor: default;
    }
  }
  .theme-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 0.75rem;
  }
  .theme-choice {
    display: grid;
    gap: 0.55rem;
    padding: 0.5rem;
    border: 1px solid var(--line);
    border-radius: 0.8rem;
    background: var(--raised);
    color: var(--muted);
    cursor: pointer;
    text-align: left;
  }
  .theme-choice > span:last-child {
    display: flex;
    align-items: center;
    gap: 0.4rem;
    padding: 0 0.2rem 0.15rem;
    font-size: 0.8rem;
    font-weight: 650;
  }
  .theme-choice.selected {
    border-color: var(--accent);
    box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent) 13%, transparent);
    color: var(--accent-ink);
  }
  .theme-preview {
    display: grid;
    min-height: 8rem;
    grid-template-columns: 28% 1fr;
    grid-template-rows: 1fr 1fr;
    gap: 0.35rem;
    padding: 0.45rem;
    border-radius: 0.55rem;
    background: #f2ede3;
  }
  .theme-preview span {
    border-radius: 0.28rem;
    background: #fffdf8;
  }
  .theme-preview span:first-child {
    grid-row: 1 / 3;
    background: #fbf7ef;
  }
  .theme-preview span:last-child {
    background: #ede4f7;
  }
  .theme-preview.dark-preview {
    background: #232127;
  }
  .theme-preview.dark-preview span {
    background: #34313a;
  }
  .theme-preview.dark-preview span:first-child {
    background: #2c2931;
  }
  .theme-preview.dark-preview span:last-child {
    background: #453a55;
  }
  .account-grid {
    align-items: start;
  }
  .account-detail,
  .server-detail {
    display: flex;
    align-items: center;
    gap: 0.8rem;
  }
  .account-detail p,
  .server-detail p {
    margin: 0.1rem 0;
    color: var(--muted);
    font-size: 0.78rem;
  }
  .account-detail small,
  .server-detail small {
    color: var(--muted);
    font-size: 0.68rem;
  }
  .account-avatar,
  .server-icon {
    display: grid;
    flex: 0 0 3rem;
    width: 3rem;
    height: 3rem;
    place-items: center;
    border-radius: 0.85rem;
    background: var(--accent-wash);
    color: var(--accent-ink);
    font-weight: 750;
  }
  .server-detail > div {
    flex: 1;
  }
  .readiness-list {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 0.5rem;
    padding: 0 1.2rem 1.2rem;
  }
  .readiness-list span {
    display: flex;
    justify-content: space-between;
    padding: 0.55rem;
    border: 1px solid var(--line);
    border-radius: 0.55rem;
    font-size: 0.68rem;
    text-transform: capitalize;
  }
  .readiness-list small {
    color: var(--danger);
  }
  .readiness-list small.positive {
    color: var(--positive);
  }
  @media (max-width: 760px) {
    .theme-grid {
      grid-template-columns: 1fr;
    }
  }
  .access-links {
    display: grid;
    padding-block: 0.5rem;
  }
  .access-links a {
    display: flex;
    align-items: center;
    gap: 0.6rem;
    padding: 0.6rem 0;
    color: var(--ink);
    font-size: 0.82rem;
    font-weight: 650;
    text-decoration: none;
  }
  .access-links a + a {
    border-top: 1px solid var(--line);
  }
  .access-links a:hover {
    color: var(--accent-ink);
  }
  .access-links :global(svg) {
    color: var(--muted);
  }
</style>
