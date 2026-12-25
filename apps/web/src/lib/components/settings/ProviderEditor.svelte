<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import { api, ApiError } from "$lib/api/client";
  import type { Provider } from "$lib/api/types";
  import Dialog from "$lib/components/Dialog.svelte";
  import { notify } from "$lib/stores/toasts";
  import { t } from "$lib/i18n";

  interface Props {
    provider: Provider;
    onclose: () => void;
    onsaved: () => void;
  }

  const { provider, onclose, onsaved }: Props = $props();

  // The dialog edits a copy; a refresh of the list behind it must not reset it.
  // svelte-ignore state_referenced_locally
  const original = $state.snapshot(provider) as Provider;
  const active = original.lifecycle_state === "active";

  let name = $state(original.display_name);
  let baseUrl = $state(original.base_url ?? "");
  let timeoutSeconds = $state(original.timeout_seconds);
  let concurrencyLimit = $state(original.concurrency_limit);
  let key = $state("");
  let saving = $state(false);
  let problem = $state("");

  const origin = (address: string) => {
    try {
      return new URL(address).origin;
    } catch {
      return address.trim();
    }
  };
  // The server sends a stored key only to the address it was saved for.
  const needsKey = $derived(
    original.credential_present &&
      origin(baseUrl) !== origin(original.base_url ?? ""),
  );

  async function save(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (saving) return;
    const changes = {
      ...(name.trim() !== original.display_name
        ? { display_name: name.trim() }
        : {}),
      ...((baseUrl.trim() || null) !== original.base_url
        ? { base_url: baseUrl.trim() || null }
        : {}),
      ...(needsKey
        ? {
            credentials:
              original.auth_strategy === "bearer_token"
                ? { bearer_token: key }
                : { api_key: key },
          }
        : {}),
      ...(timeoutSeconds !== original.timeout_seconds
        ? { timeout_seconds: timeoutSeconds }
        : {}),
      ...(concurrencyLimit !== original.concurrency_limit
        ? { concurrency_limit: concurrencyLimit }
        : {}),
    };
    if (!Object.keys(changes).length) {
      onclose();
      return;
    }
    saving = true;
    problem = "";
    try {
      await api<Provider>(`/providers/${original.id}`, {
        method: "PATCH",
        json: { expected_version: original.version, ...changes },
      });
      notify(t("Provider saved."), "positive");
      onsaved();
    } catch (error) {
      problem =
        error instanceof ApiError && error.status < 500
          ? error.message
          : t(
              "Could not confirm the change. Close this window and check the provider before trying again.",
            );
    } finally {
      saving = false;
    }
  }
</script>

<Dialog labelledby="provider-editor-title" busy={saving} {onclose}>
  <div class="modal card">
    <div class="card-header">
      <h2 id="provider-editor-title">{t("Edit provider")}</h2>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close")}
        disabled={saving}
        onclick={onclose}><X size={18} /></button
      >
    </div>
    <form class="modal-form" onsubmit={save}>
      <label class="field"
        ><span>{t("Name")}</span><input
          class="input"
          bind:value={name}
          maxlength="160"
          disabled={saving}
          required
        /></label
      >
      {#if active}
        <p class="muted small-copy">
          {t(
            "Only the name of an active provider can change here, because earlier runs refer to the rest. For a new address, add a provider and retire this one. The key and the spending limits have their own buttons.",
          )}
        </p>
      {:else}
        {#if original.auth_strategy !== "service_account"}
          <label class="field"
            ><span
              >{t("Address")}
              <small>{t("empty for the standard one")}</small></span
            ><input
              class="input"
              bind:value={baseUrl}
              placeholder="https://…"
              disabled={saving}
            /></label
          >
        {/if}
        {#if needsKey}
          <label class="field"
            ><span
              >{t("Key")}
              <small
                >{t(
                  "needed again, because the saved one is only sent to the old address",
                )}</small
              ></span
            ><input
              class="input"
              type="password"
              autocomplete="off"
              bind:value={key}
              disabled={saving}
              required
            /></label
          >
        {/if}
        <div class="two-column">
          <label class="field"
            ><span>{t("Timeout (seconds)")}</span><input
              class="input"
              type="number"
              min="1"
              max="600"
              bind:value={timeoutSeconds}
              disabled={saving}
              required
            /></label
          ><label class="field"
            ><span>{t("Requests at once")}</span><input
              class="input"
              type="number"
              min="1"
              max="100"
              bind:value={concurrencyLimit}
              disabled={saving}
              required
            /></label
          >
        </div>
      {/if}
      {#if problem}<p class="field-error" role="alert">{problem}</p>{/if}
      <div class="modal-actions">
        <button
          class="button ghost"
          type="button"
          disabled={saving}
          onclick={onclose}>{t("Cancel")}</button
        ><button class="button primary" type="submit" disabled={saving}
          >{#if saving}<LoaderCircle class="spin" size={16} />{/if}
          {t("Save")}</button
        >
      </div>
    </form>
  </div>
</Dialog>

<style>
  .modal {
    width: min(100%, 38rem);
    max-height: calc(100vh - 2rem);
    overflow: auto;
    box-shadow: var(--shadow-md);
  }
  .modal-form {
    display: grid;
    gap: 1rem;
    padding: 1.2rem;
  }
  .modal-form p {
    margin: 0;
  }
  .field-error {
    color: var(--danger);
    font-size: 0.8rem;
  }
  .modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.5rem;
  }
</style>
