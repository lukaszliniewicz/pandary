<script lang="ts">
  import Hash from "@lucide/svelte/icons/hash";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Save from "@lucide/svelte/icons/save";
  import { onDestroy, onMount } from "svelte";
  import { api, ApiError } from "$lib/api/client";
  import type { RecordCodeSettings } from "$lib/api/types";
  import { newUuid } from "$lib/browserCrypto";
  import { authState } from "$lib/stores/auth";
  import { notify } from "$lib/stores/toasts";
  import { t } from "$lib/i18n";

  let settings = $state<RecordCodeSettings | null>(null);
  let style = $state<RecordCodeSettings["default_style"]>("number");
  let autoAssign = $state(true);
  let loading = $state(true);
  let saving = $state(false);
  let error = $state("");
  let disposed = false;
  let loadRequest = 0;
  // Retained for an unchanged draft so a retry after a lost response replays.
  let pending: { signature: string; operationId: string } | null = null;

  const canManage = $derived(
    $authState.status === "authenticated" &&
      ($authState.session.role === "owner" ||
        $authState.session.role === "admin"),
  );
  const dirty = $derived(
    settings !== null &&
      (style !== settings.default_style ||
        autoAssign !== settings.auto_assign_containers),
  );

  onMount(() => void load());
  onDestroy(() => {
    disposed = true;
    loadRequest += 1;
  });

  async function fetchSettings(): Promise<RecordCodeSettings | null> {
    const request = ++loadRequest;
    const value = await api<RecordCodeSettings>("/catalogue/code-settings");
    return disposed || request !== loadRequest ? null : value;
  }

  async function load(): Promise<void> {
    loading = true;
    error = "";
    try {
      const value = await fetchSettings();
      if (!value) return;
      settings = value;
      style = value.default_style;
      autoAssign = value.auto_assign_containers;
    } catch (reason) {
      if (!disposed)
        error =
          reason instanceof Error
            ? reason.message
            : t("Code settings could not be loaded.");
    } finally {
      if (!disposed) loading = false;
    }
  }

  async function save(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (!settings || !canManage || saving || !dirty) return;
    const signature = JSON.stringify([settings.version, style, autoAssign]);
    if (pending?.signature !== signature)
      pending = { signature, operationId: newUuid() };
    saving = true;
    try {
      const saved = await api<RecordCodeSettings>("/catalogue/code-settings", {
        method: "PUT",
        json: {
          expected_version: settings.version,
          default_style: style,
          auto_assign_containers: autoAssign,
          operation_id: pending.operationId,
        },
      });
      if (disposed) return;
      pending = null;
      settings = saved;
      style = saved.default_style;
      autoAssign = saved.auto_assign_containers;
      notify(t("Code settings saved."), "positive");
    } catch (reason) {
      if (disposed) return;
      if (reason instanceof ApiError && reason.status === 409) {
        // Keep the draft and pick up the newer version for the next save.
        pending = null;
        try {
          const latest = await fetchSettings();
          if (latest) settings = latest;
        } catch {
          // The warning below still applies; the next save reports any error.
        }
        notify(
          t(
            "Code settings changed elsewhere. The latest version is loaded; save again to apply your choice.",
          ),
          "warning",
        );
      } else
        notify(
          reason instanceof Error
            ? reason.message
            : t("Code settings could not be saved."),
          "danger",
        );
    } finally {
      if (!disposed) saving = false;
    }
  }
</script>

<section class="card code-settings" aria-labelledby="code-settings-title">
  <header class="code-header">
    <span class="code-icon"><Hash size={18} /></span>
    <div>
      <h2 id="code-settings-title">{t("Codes")}</h2>
      <p class="muted small-copy">
        {t(
          "Short codes you can write on a box or say aloud. A code belongs to its record, and a replaced code still finds it.",
        )}
      </p>
    </div>
  </header>

  {#if !canManage}<p class="code-readonly" role="status">
      {t(
        "You can read these settings, but only workspace owners and admins can change them.",
      )}
    </p>{/if}
  {#if loading}
    <div class="empty-row">
      <LoaderCircle class="spin" size={18} />
      {t("Loading code settings…")}
    </div>
  {:else if error}
    <div class="form-error code-error" role="alert">
      <span>{error}</span>
      <button class="button small" type="button" onclick={() => void load()}
        >{t("Retry")}</button
      >
    </div>
  {:else if settings}
    <form class="code-form" onsubmit={save}>
      <fieldset class="code-options">
        <legend>{t("Default style")}</legend>
        <label
          ><input
            type="radio"
            name="code-style"
            value="number"
            bind:group={style}
            disabled={!canManage || saving}
          />
          {t("Numbers: 1, 2, 3")}</label
        >
        <label
          ><input
            type="radio"
            name="code-style"
            value="prefixed"
            bind:group={style}
            disabled={!canManage || saving}
          />
          {t("Type and number: box_1, shelf_1, container_1")}</label
        >
      </fieldset>
      <div class="code-auto">
        <label
          ><input
            type="checkbox"
            bind:checked={autoAssign}
            disabled={!canManage || saving}
            aria-describedby="code-auto-help"
          />
          {t("Give new containers a code automatically")}</label
        >
        <small id="code-auto-help" class="muted"
          >{t(
            "Applies to new boxes, shelves and other places, and to records switched to hold things.",
          )}</small
        >
      </div>
      {#if canManage}<div class="code-actions">
          <button
            class="button primary small"
            type="submit"
            disabled={saving || !dirty}
            >{#if saving}<LoaderCircle class="spin" size={15} />{:else}<Save
                size={15}
              />{/if}
            {t("Save code settings")}</button
          >
        </div>{/if}
    </form>
  {/if}
</section>

<style>
  .code-settings {
    margin-top: 1rem;
  }
  .code-header {
    display: flex;
    align-items: flex-start;
    gap: 0.75rem;
    padding: 1rem;
    border-bottom: 1px solid var(--line);
  }
  .code-header h2 {
    margin: 0 0 0.25rem;
  }
  .code-header p {
    margin: 0;
  }
  .code-icon {
    display: grid;
    flex: 0 0 2.4rem;
    width: 2.4rem;
    height: 2.4rem;
    place-items: center;
    border-radius: 0.72rem;
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .code-readonly {
    margin: 0.8rem 1rem 0;
    color: var(--muted);
    font-size: 0.8rem;
  }
  .empty-row {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    padding: 1rem;
    color: var(--muted);
  }
  .code-error {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
    margin: 1rem;
  }
  .code-form {
    display: grid;
    gap: 1rem;
    padding: 1rem;
  }
  .code-options {
    display: grid;
    gap: 0.55rem;
    margin: 0;
    padding: 0;
    border: 0;
  }
  .code-options legend {
    margin-bottom: 0.45rem;
    padding: 0;
    color: var(--muted);
    font-size: 0.76rem;
    font-weight: 690;
  }
  .code-options label,
  .code-auto label {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    font-size: 0.85rem;
  }
  .code-auto {
    display: grid;
    gap: 0.25rem;
  }
  .code-auto small {
    padding-left: 1.5rem;
    font-size: 0.72rem;
  }
  .code-actions {
    display: flex;
    justify-content: flex-end;
  }
  @media (max-width: 680px) {
    .code-error {
      align-items: stretch;
      flex-direction: column;
    }
  }
</style>
