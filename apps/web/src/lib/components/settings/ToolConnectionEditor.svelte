<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import { api, ApiError } from "$lib/api/client";
  import { PROVIDER_CALL_TIMEOUT_MS } from "$lib/api/timeouts";
  import type { ToolConnection } from "$lib/api/types";
  import Dialog from "$lib/components/Dialog.svelte";
  import { notify } from "$lib/stores/toasts";
  import { toolConnectionChanges, toolCredentials } from "$lib/tools";
  import { t } from "$lib/i18n";

  interface Props {
    connection: ToolConnection;
    mode: "edit" | "key";
    onclose: () => void;
    onsaved: () => void;
  }

  const { connection, mode, onclose, onsaved }: Props = $props();

  // The dialog edits a copy; a refresh of the list behind it must not reset it.
  // svelte-ignore state_referenced_locally
  const original = $state.snapshot(connection) as ToolConnection;
  const text = (value: unknown) => (typeof value === "string" ? value : "");
  const hours = (value: unknown, fallback: number) =>
    typeof value === "number" ? value / 3600 : fallback;

  let name = $state(original.display_name);
  let endpoint = $state(original.endpoint ?? "");
  let contact = $state(text(original.options.contact));
  let readerEndpoint = $state(text(original.options.reader_endpoint));
  let requestsPerMinute = $state(
    Number(original.rate_limits.requests_per_minute ?? 60),
  );
  let concurrencyLimit = $state(
    Number(original.rate_limits.concurrency_limit ?? 2),
  );
  let cacheEnabled = $state(original.cache_policy.enabled === true);
  let cacheTtlHours = $state(hours(original.cache_policy.ttl_seconds, 168));
  let staleIfErrorHours = $state(
    hours(original.cache_policy.stale_if_error_seconds, 336),
  );
  let apiKey = $state("");
  let saving = $state(false);
  let problem = $state("");

  const active = original.lifecycle_state === "active";

  async function save(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (saving) return;
    saving = true;
    problem = "";
    try {
      if (mode === "key") {
        const result = await api<{ success: boolean; detail: string }>(
          `/tool-connections/${original.id}/rotate-credentials`,
          {
            method: "POST",
            timeoutMs: PROVIDER_CALL_TIMEOUT_MS,
            json: {
              expected_version: original.version,
              credentials: toolCredentials(
                original.adapter_type,
                apiKey.trim(),
              ),
            },
          },
        );
        if (!result.success) {
          problem = t("{detail} The stored key is still in use.", {
            detail: result.detail,
          });
          return;
        }
        notify(t("New key checked and saved."), "positive");
      } else {
        const changes = toolConnectionChanges(original, {
          name,
          endpoint,
          contact,
          readerEndpoint,
          requestsPerMinute,
          concurrencyLimit,
          cacheEnabled,
          cacheTtlHours,
          staleIfErrorHours,
        });
        if (Object.keys(changes).length) {
          await api<ToolConnection>(`/tool-connections/${original.id}`, {
            method: "PATCH",
            json: { expected_version: original.version, ...changes },
          });
          notify(
            Object.keys(changes).some((key) => key !== "display_name")
              ? t("Connection saved. Test it before a policy can use it.")
              : t("Connection renamed."),
            "positive",
          );
        }
      }
      onsaved();
    } catch (error) {
      problem =
        error instanceof ApiError && error.status < 500
          ? error.message
          : t(
              "Could not confirm the change. Close this window and check the connection before trying again.",
            );
    } finally {
      saving = false;
    }
  }
</script>

<Dialog labelledby="tool-connection-editor-title" busy={saving} {onclose}>
  <div class="modal card">
    <div class="card-header">
      <h2 id="tool-connection-editor-title">
        {mode === "key" ? t("Replace the key") : t("Edit connection")}
      </h2>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close")}
        disabled={saving}
        onclick={onclose}><X size={18} /></button
      >
    </div>
    <form class="modal-form" onsubmit={save}>
      {#if mode === "key"}
        <p class="muted small-copy">
          {t(
            "Pandary tries the new key for {name} first. If the check fails, the stored one stays in use.",
            { name: original.display_name },
          )}
        </p>
        <label class="field"
          ><span>{t("New API key")}</span><input
            class="input"
            type="password"
            autocomplete="off"
            bind:value={apiKey}
            disabled={saving}
            required
          /></label
        >
      {:else}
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
              "Only the name of an active connection can change, because earlier research refers to the rest. For other settings, add a new connection and retire this one.",
            )}
          </p>
        {:else}
          {#if original.adapter_type !== "book_catalogues"}<label class="field"
              ><span
                >{t("Endpoint")}
                <small>{t("empty for the standard address")}</small></span
              ><input
                class="input"
                bind:value={endpoint}
                placeholder="https://…"
                disabled={saving}
              /></label
            >{/if}
          {#if original.adapter_type === "jina_search_reader"}<label
              class="field"
              ><span
                >{t("Reader endpoint")}
                <small>{t("empty for the standard address")}</small></span
              ><input
                class="input"
                bind:value={readerEndpoint}
                placeholder="https://r.jina.ai"
                disabled={saving}
              /></label
            >{/if}
          {#if ["open_library", "book_catalogues"].includes(original.adapter_type)}<label
              class="field"
              ><span>{t("Contact identity")}</span><input
                class="input"
                bind:value={contact}
                required={original.adapter_type === "open_library"}
                placeholder={t("you@example.com or application URL")}
                disabled={saving}
              /></label
            >{/if}
          <div class="two-column">
            <label class="field"
              ><span>{t("Requests per minute")}</span><input
                class="input"
                type="number"
                min="1"
                max="100000"
                bind:value={requestsPerMinute}
                disabled={saving}
                required
              /></label
            ><label class="field"
              ><span>{t("Concurrent requests")}</span><input
                class="input"
                type="number"
                min="1"
                max="1000"
                bind:value={concurrencyLimit}
                disabled={saving}
                required
              /></label
            >
          </div>
          <label class="check-row"
            ><input
              type="checkbox"
              bind:checked={cacheEnabled}
              disabled={saving}
            /><span><strong>{t("Reuse identical research")}</strong></span
            ></label
          >
          {#if cacheEnabled}<div class="two-column">
              <label class="field"
                ><span>{t("Fresh for (hours)")}</span><input
                  class="input"
                  type="number"
                  min="0.01"
                  step="any"
                  max="8760"
                  bind:value={cacheTtlHours}
                  disabled={saving}
                  required
                /></label
              ><label class="field"
                ><span>{t("Stale fallback for (hours)")}</span><input
                  class="input"
                  type="number"
                  min="0.01"
                  step="any"
                  max="8760"
                  bind:value={staleIfErrorHours}
                  disabled={saving}
                  required
                /></label
              >
            </div>{/if}
        {/if}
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
          {mode === "key" ? t("Check and save") : t("Save")}</button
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
  .check-row {
    display: flex;
    align-items: center;
    gap: 0.55rem;
    font-size: 0.8rem;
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
