<script lang="ts">
  import { resolve } from "$app/paths";
  import { api } from "$lib/api/client";
  import ConfirmIdentityDialog from "$lib/components/ConfirmIdentityDialog.svelte";
  import { failureReason } from "$lib/components/LoadError.svelte";
  import type { IdentityProof } from "$lib/secondFactor";
  import { refreshAuth } from "$lib/stores/auth";
  import { notify } from "$lib/stores/toasts";
  import Rich from "$lib/components/Rich.svelte";
  import { listed, rich, t } from "$lib/i18n";

  interface DeletionPreview {
    owned_workspaces: { id: string; name: string; administrators: number }[];
    workspaces: string[];
    app_passwords: number;
    devices: number;
  }

  interface Props {
    account: string;
    disabled?: boolean;
  }

  const { account, disabled = false }: Props = $props();

  let preview = $state<DeletionPreview | null>(null);
  let asking = $state(false);
  let loading = $state(false);

  const owned = $derived(preview?.owned_workspaces ?? []);

  async function begin(): Promise<void> {
    loading = true;
    try {
      preview = await api<DeletionPreview>("/auth/delete-account");
      asking = preview.owned_workspaces.length === 0;
    } catch (reason) {
      notify(
        t("Your account could not be checked. {reason}", {
          reason: failureReason(reason),
        }),
        "danger",
      );
    } finally {
      loading = false;
    }
  }

  async function remove(proof: IdentityProof): Promise<void> {
    await api<void>("/auth/delete-account", {
      method: "POST",
      json: { ...proof, confirm_email: account },
    });
    asking = false;
    notify(t("Your account was deleted."), "positive");
    await refreshAuth();
  }
</script>

<section class="card" aria-labelledby="delete-account-title">
  <div>
    <h2 id="delete-account-title">{t("Delete your account")}</h2>
    <p class="muted small-copy">
      {t("What you added stays in the workspace, without your name.")}
    </p>
    {#if owned.length}
      <p class="blocked" role="status">
        <Rich
          parts={rich(
            "You own {owned}. Hand {count, plural, one {it} other {them}} over first, in <link>People & access</link>.",
            {
              owned: listed(owned.map((workspace) => workspace.name)),
              count: owned.length,
            },
          )}
          >{#snippet link(text)}<a
              href={resolve("/settings?tab=People+%26+access")}>{text}</a
            >{/snippet}</Rich
        >{#if owned.some((workspace) => workspace.administrators === 0)}
          {t(
            "Somebody has to be an administrator before they can become the owner.",
          )}{/if}
      </p>
    {/if}
  </div>
  <button
    class="button ghost"
    type="button"
    disabled={disabled || loading}
    onclick={begin}>{t("Delete account")}</button
  >
</section>

{#if asking && preview}
  <ConfirmIdentityDialog
    title={t("Delete your account?")}
    confirm={t("Delete my account")}
    danger
    typed={{
      label: t("Type {account} to confirm", { account }),
      expected: account,
    }}
    action={remove}
    onclose={() => (asking = false)}
  >
    <p>
      {#if preview.devices && preview.app_passwords}
        {t(
          "This cannot be undone. Your name, address and password are removed, and you are signed out everywhere, including {devices, plural, one {# device} other {# devices}} and {appPasswords, plural, one {# app password} other {# app passwords}}.",
          {
            devices: preview.devices,
            appPasswords: preview.app_passwords,
          },
        )}
      {:else if preview.devices}
        {t(
          "This cannot be undone. Your name, address and password are removed, and you are signed out everywhere, including {devices, plural, one {# device} other {# devices}}.",
          { devices: preview.devices },
        )}
      {:else if preview.app_passwords}
        {t(
          "This cannot be undone. Your name, address and password are removed, and you are signed out everywhere, including {appPasswords, plural, one {# app password} other {# app passwords}}.",
          { appPasswords: preview.app_passwords },
        )}
      {:else}
        {t(
          "This cannot be undone. Your name, address and password are removed, and you are signed out everywhere.",
        )}
      {/if}
    </p>
    {#if preview.workspaces.length}
      <p>
        {t(
          "Records, photos and notes that you added stay in {workspaces}, without your name.",
          { workspaces: listed(preview.workspaces) },
        )}
      </p>
    {/if}
  </ConfirmIdentityDialog>
{/if}

<style>
  section {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    margin-top: 1rem;
    padding: 1.15rem;
  }
  h2,
  p {
    margin: 0;
  }
  .blocked {
    max-width: 44rem;
    margin-top: 0.6rem;
    font-size: 0.88rem;
    line-height: 1.5;
  }
  .blocked a {
    color: var(--accent-ink);
    font-weight: 650;
  }
  .button {
    flex: none;
  }
  @media (max-width: 560px) {
    section {
      flex-direction: column;
      align-items: stretch;
    }
  }
</style>
