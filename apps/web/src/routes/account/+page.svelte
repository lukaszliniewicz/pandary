<script lang="ts">
  import Bell from "@lucide/svelte/icons/bell";
  import Laptop from "@lucide/svelte/icons/laptop";
  import Plug from "@lucide/svelte/icons/plug";
  import UserRound from "@lucide/svelte/icons/user-round";
  import { goto } from "$app/navigation";
  import { resolve } from "$app/paths";
  import { page } from "$app/state";
  import AccountSecurity from "$lib/components/AccountSecurity.svelte";
  import IntegrationTokens from "$lib/components/IntegrationTokens.svelte";
  import LanguageChooser from "$lib/components/LanguageChooser.svelte";
  import NotificationChannels from "$lib/components/NotificationChannels.svelte";
  import PageHeader from "$lib/components/PageHeader.svelte";
  import SessionsAndDevices from "$lib/components/SessionsAndDevices.svelte";
  import { t } from "$lib/i18n";

  const tabs = [
    { key: "account", label: t("Account"), icon: UserRound },
    { key: "notifications", label: t("Notifications"), icon: Bell },
    { key: "integrations", label: t("MCP & integrations"), icon: Plug },
    { key: "sessions", label: t("Sessions & devices"), icon: Laptop },
  ] as const;
  type AccountTab = (typeof tabs)[number]["key"];

  // The address names the tab, so a link can open one directly and only the open
  // tab mounts: sessions and devices are not fetched until asked for.
  const activeTab = $derived<AccountTab>(
    tabs.find((tab) => tab.key === page.url.searchParams.get("tab"))?.key ??
      "account",
  );

  function chooseTab(key: AccountTab): void {
    if (key === activeTab) return;
    void goto(
      key === "account" ? resolve("/account") : resolve(`/account?tab=${key}`),
      { replaceState: true, noScroll: true, keepFocus: true },
    );
  }
</script>

<PageHeader
  title={t("Your ways into Pandary.")}
  description={t(
    "Change your password, choose your notifications, connect phones and MCP clients, and revoke anything you no longer trust.",
  )}
/>

<nav class="tabs account-tabs" aria-label={t("Account sections")}>
  {#each tabs as tab (tab.key)}
    {@const Icon = tab.icon}
    <button
      aria-current={activeTab === tab.key ? "page" : undefined}
      class:active={activeTab === tab.key}
      class="tab"
      type="button"
      onclick={() => chooseTab(tab.key)}><Icon size={16} /> {tab.label}</button
    >
  {/each}
</nav>

{#if activeTab === "notifications"}
  <NotificationChannels />
{:else if activeTab === "integrations"}
  <IntegrationTokens />
{:else if activeTab === "sessions"}
  <SessionsAndDevices />
{:else}
  <section class="card language-card">
    <label for="language">{t("Language")}</label>
    <LanguageChooser id="language" />
    <p class="muted small-copy">
      {t("Only for this browser. Other people and devices choose their own.")}
    </p>
  </section>
  <AccountSecurity />
{/if}

<style>
  .language-card {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.5rem 1rem;
    margin-bottom: 1rem;
    padding: 1rem 1.25rem;
  }
  .language-card label {
    font-weight: 650;
  }
  .language-card p {
    margin: 0;
  }
  /* On a phone the four sections share the width instead of scrolling. */
  @media (max-width: 560px) {
    .account-tabs {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .account-tabs .tab {
      justify-content: center;
      padding: 0.4rem 0.35rem;
      line-height: 1.2;
      text-align: center;
    }
    .account-tabs .tab :global(svg) {
      display: none;
    }
  }
</style>
