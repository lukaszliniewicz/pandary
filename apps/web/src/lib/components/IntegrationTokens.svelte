<script lang="ts">
  import Copy from "@lucide/svelte/icons/copy";
  import KeyRound from "@lucide/svelte/icons/key-round";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Plus from "@lucide/svelte/icons/plus";
  import RefreshCw from "@lucide/svelte/icons/refresh-cw";
  import X from "@lucide/svelte/icons/x";
  import { onMount } from "svelte";
  import { api } from "$lib/api/client";
  import { newUuid } from "$lib/browserCrypto";
  import {
    integrationDate,
    integrationImportCommand,
    integrationPermissions,
    type IntegrationCredential,
    type IntegrationIssueResponse,
    type IntegrationScope,
  } from "$lib/integrations";
  import { authState } from "$lib/stores/auth";
  import { t } from "$lib/i18n";

  let credentials = $state<IntegrationCredential[]>([]);
  let issued = $state<IntegrationIssueResponse | null>(null);
  let showSecret = $state(false);
  let name = $state("");
  let permissions = $state("read-only");
  let allowReview = $state(true);
  let allowCapture = $state(false);
  let allowOrganise = $state(false);
  let lifetime = $state(365);
  let loading = $state(true);
  let busy = $state("");
  let error = $state("");
  let issueError = $state("");
  let copyStatus = $state("");
  let serverCopyStatus = $state("");
  let operationId: string | null = null;
  let disposed = false;
  let generation = 0;

  const workspaceName = $derived(
    $authState.status === "authenticated"
      ? $authState.session.workspace.name
      : null,
  );
  const active = $derived(
    credentials.filter(
      (value) => !value.revoked_at && Date.parse(value.expires_at) > Date.now(),
    ),
  );
  const inactive = $derived(
    credentials.filter(
      (value) => value.revoked_at || Date.parse(value.expires_at) <= Date.now(),
    ),
  );
  const importCommand = $derived(
    issued ? integrationImportCommand(location.origin, issued.credential) : "",
  );
  const mcpUrl = $derived(`${location.origin}/api/v1/mcp`);

  function identity(): string {
    return $authState.status === "authenticated"
      ? `${$authState.session.account_id}:${$authState.session.workspace_id}:${$authState.session.session_id}`
      : $authState.status;
  }

  function headers(): Record<string, string> {
    return $authState.status === "authenticated"
      ? { "X-Pandary-Workspace-Id": $authState.session.workspace_id }
      : {};
  }

  onMount(() => {
    void load();
    return () => {
      disposed = true;
      issued = null;
    };
  });

  async function load(): Promise<void> {
    const request = ++generation;
    const owner = identity();
    const current = () =>
      !disposed && request === generation && owner === identity();
    loading = true;
    error = "";
    try {
      const next = await api<IntegrationCredential[]>("/integrations", {
        headers: headers(),
      });
      if (current()) credentials = next;
    } catch (failure) {
      if (current())
        error =
          failure instanceof Error
            ? failure.message
            : t("Could not load app passwords.");
    } finally {
      if (current()) loading = false;
    }
  }

  async function create(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (disposed || busy || loading || issued) return;
    if (!name.trim()) {
      issueError = t("Name the client that will use this password.");
      return;
    }
    const owner = identity();
    const current = () => !disposed && owner === identity();
    operationId ??= newUuid();
    const scopes: IntegrationScope[] = ["catalogue:read"];
    if (allowOrganise) scopes.push("catalogue:write");
    if (allowCapture) scopes.push("capture:write");
    if (permissions === "processing") {
      scopes.push("processing:run");
      if (allowReview) scopes.push("review:write");
    }
    busy = "create";
    issueError = "";
    try {
      const response = await api<IntegrationIssueResponse>("/integrations", {
        method: "POST",
        headers: headers(),
        json: {
          id: operationId,
          name: name.trim(),
          scopes,
          expires_in_days: lifetime,
        },
      });
      if (!current()) return;
      issued = response;
      showSecret = false;
      copyStatus = "";
      name = "";
      operationId = null;
      await load();
    } catch (failure) {
      if (!current()) return;
      issueError = `${
        failure instanceof Error
          ? failure.message
          : t("Could not create the app password.")
      } ${t("If the request completed, its entry will appear below. Revoke that entry if you did not receive its password.")}`;
      await load();
      // A successful read lets the user resolve an ambiguous creation explicitly.
      // Until then, retain the same ID so a retry cannot create another credential.
      if (
        current() &&
        !error &&
        !credentials.some((value) => value.id === operationId)
      )
        operationId = null;
    } finally {
      if (current()) busy = "";
    }
  }

  async function revoke(value: IntegrationCredential): Promise<void> {
    if (disposed || busy) return;
    const owner = identity();
    const current = () => !disposed && owner === identity();
    busy = value.id;
    error = "";
    try {
      await api<void>(`/integrations/${value.id}/revoke`, {
        method: "POST",
        headers: headers(),
      });
      if (!current()) return;
      if (issued?.credential.id === value.id) issued = null;
      if (operationId === value.id) operationId = null;
      await load();
    } catch (failure) {
      if (current())
        error =
          failure instanceof Error
            ? failure.message
            : t("Could not revoke the app password.");
    } finally {
      if (current()) busy = "";
    }
  }

  async function copyPassword(): Promise<void> {
    if (!issued) return;
    const owner = identity();
    const token = issued.access_token;
    try {
      await navigator.clipboard.writeText(token);
      if (!disposed && owner === identity() && issued?.access_token === token)
        copyStatus = t("Copied. Use it as your MCP client's bearer token.");
    } catch {
      if (!disposed && owner === identity())
        copyStatus = t(
          "Clipboard access failed. Reveal the password and copy it manually.",
        );
    }
  }

  async function copyServerUrl(): Promise<void> {
    const owner = identity();
    try {
      await navigator.clipboard.writeText(mcpUrl);
      if (!disposed && owner === identity())
        serverCopyStatus = t("Server URL copied.");
    } catch {
      if (!disposed && owner === identity())
        serverCopyStatus = t(
          "Clipboard access failed. Select the server URL and copy it manually.",
        );
    }
  }
</script>

<section class="card integration-card" aria-labelledby="integrations-title">
  <header class="card-header">
    <div>
      <h2 id="integrations-title">
        <KeyRound size={20} />
        {t("MCP & integrations")}
      </h2>
      <p class="muted">
        {workspaceName
          ? t(
              "App passwords for {workspaceName}. Each client gets its own permissions and expiry.",
              { workspaceName },
            )
          : t(
              "App passwords for this workspace. Each client gets its own permissions and expiry.",
            )}
      </p>
    </div>
    <button
      class="icon-button"
      aria-label={t("Reload app passwords")}
      title={t("Reload")}
      disabled={loading || Boolean(busy)}
      onclick={() => void load()}><RefreshCw size={18} /></button
    >
  </header>

  <div class="integration-body">
    <p class="muted">
      {t(
        "Add this server URL to your MCP client using Streamable HTTP. Create an app password below and use it as the bearer token. Your client connects directly to Pandary.",
      )}
    </p>
    <div class="server-connection">
      <label
        >{t("MCP server URL")}<input
          class="input"
          readonly
          value={mcpUrl}
          spellcheck="false"
        /></label
      ><button class="button" type="button" onclick={() => void copyServerUrl()}
        ><Copy size={16} />{t("Copy server URL")}</button
      >
      {#if serverCopyStatus}<p role="status">{serverCopyStatus}</p>{/if}
    </div>
    <form onsubmit={create} aria-label={t("Create an app password")}>
      <label
        >{t("Client name")}<input
          bind:value={name}
          class="input"
          required
          maxlength="160"
          placeholder={t("Codex on Fedora")}
          disabled={Boolean(busy) || issued !== null}
        /></label
      >
      <div class="form-options">
        <label
          >{t("Access")}<select
            bind:value={permissions}
            class="select"
            disabled={Boolean(busy) || issued !== null}
            ><option value="read-only">{t("Read the catalogue")}</option><option
              value="processing">{t("Read and process captures")}</option
            ></select
          ></label
        >
        <label
          >{t("Expires after")}<select
            bind:value={lifetime}
            class="select"
            disabled={Boolean(busy) || issued !== null}
            ><option value={30}>{t("30 days")}</option><option value={90}
              >{t("90 days")}</option
            ><option value={365}>{t("1 year")}</option><option value={3650}
              >{t("10 years")}</option
            ></select
          ></label
        >
      </div>
      <label class="review-option"
        ><input
          type="checkbox"
          bind:checked={allowCapture}
          disabled={Boolean(busy) || issued !== null}
        />
        {t("Allow uploading photos, PDFs and new captures")}</label
      >
      <div class="permission-option">
        <label class="review-option"
          ><input
            type="checkbox"
            bind:checked={allowOrganise}
            disabled={Boolean(busy) || issued !== null}
            aria-describedby="organise-permission-help"
          />
          {t("Organise and edit the catalogue")}</label
        >
        <p id="organise-permission-help" class="muted permission-note">
          {integrationPermissions["catalogue:write"].description}
        </p>
      </div>
      {#if permissions === "processing"}<label class="review-option"
          ><input
            type="checkbox"
            bind:checked={allowReview}
            disabled={Boolean(busy) || issued !== null}
          />
          {t("Allow accepting, editing and rejecting proposals")}</label
        >{/if}
      <p class="muted permission-note">
        {t(
          "Limited by your account's permissions. Account and installation settings are excluded.",
        )}
      </p>
      {#if issueError}<p class="error-text" role="alert">{issueError}</p>{/if}
      <button
        class="button primary"
        type="submit"
        disabled={loading || Boolean(busy) || issued !== null}
        >{#if busy === "create"}<LoaderCircle
            size={18}
            class="spin"
          />{:else}<Plus size={18} />{/if}{t("Create app password")}</button
      >
    </form>

    {#if issued}
      <div class="issued-password" aria-label={t("New app password")}>
        <div class="issued-heading">
          <h3>{issued.credential.name}</h3>
          <button
            class="icon-button"
            aria-label={t("Dismiss the new app password")}
            title={t("Dismiss")}
            onclick={() => {
              issued = null;
              copyStatus = "";
            }}><X size={18} /></button
          >
        </div>
        <p>{t("Save this password now. Pandary will not display it again.")}</p>
        <label
          >{t("App password")}<input
            type={showSecret ? "text" : "password"}
            class="input"
            readonly
            value={issued.access_token}
            autocomplete="off"
            spellcheck="false"
          /></label
        >
        <div class="password-actions">
          <button
            class="button"
            type="button"
            onclick={() => (showSecret = !showSecret)}
            >{showSecret ? t("Hide") : t("Reveal")}</button
          ><button
            class="button"
            type="button"
            onclick={() => void copyPassword()}
            ><Copy size={16} />{t("Copy app password")}</button
          >
        </div>
        {#if copyStatus}<p role="status">{copyStatus}</p>{/if}
        <p class="muted">
          {t(
            "In your MCP client, choose bearer-token authentication and enter this app password. Clients with an OAuth option should turn it off for this connection.",
          )}
        </p>
        <details>
          <summary>{t("Local stdio setup")}</summary>
          <p class="muted">
            {t(
              "If your client needs a local adapter, run this command and enter the app password at its private prompt:",
            )}
          </p>
          <pre>{importCommand}</pre>
        </details>
      </div>
    {/if}

    {#if error}<p class="error-text" role="alert">{error}</p>{/if}
    {#if loading}<p class="muted" role="status">
        {t("Loading app passwords…")}
      </p>
    {:else if active.length === 0}<p class="muted">
        {t("No active app passwords in this workspace.")}
      </p>{/if}
    <div class="credential-list">
      {#each active as value (value.id)}
        <article class="credential-row">
          <div class="credential-copy">
            <h3>{value.name}</h3>
            <p class="muted">
              {t("Last used {lastUsedAt} · expires {expiresAt}", {
                lastUsedAt: integrationDate(value.last_used_at),
                expiresAt: integrationDate(value.expires_at),
              })}
            </p>
            <div class="credential-scopes">
              {#each value.scopes as scope (scope)}<span class="badge"
                  >{integrationPermissions[scope].label}</span
                >{/each}
            </div>
          </div>
          <button
            class="button"
            disabled={Boolean(busy)}
            onclick={() => void revoke(value)}
            aria-label={t("Revoke {name}", { name: value.name })}
            >{#if busy === value.id}<LoaderCircle
                size={16}
                class="spin"
              />{:else}<X size={16} />{/if}{t("Revoke")}</button
          >
        </article>
      {/each}
    </div>
    {#if inactive.length}
      <details class="inactive-credentials">
        <summary
          >{t("Expired or revoked · {count, number}", {
            count: inactive.length,
          })}</summary
        >
        <div class="credential-list">
          {#each inactive as value (value.id)}<article class="credential-row">
              <div class="credential-copy">
                <h3>{value.name}</h3>
                <p class="muted">
                  {value.revoked_at
                    ? t("Revoked {revokedAt}", {
                        revokedAt: integrationDate(value.revoked_at),
                      })
                    : t("Expired {expiresAt}", {
                        expiresAt: integrationDate(value.expires_at),
                      })}
                </p>
              </div>
            </article>{/each}
        </div>
      </details>
    {/if}
  </div>
</section>

<style>
  .integration-card {
    min-width: 0;
  }
  .card-header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 1rem;
  }
  h2,
  .issued-heading {
    display: flex;
    align-items: center;
    gap: 0.65rem;
  }
  .issued-heading {
    justify-content: space-between;
  }
  .integration-body {
    display: grid;
    gap: 1.25rem;
    padding: 1.25rem;
  }
  form,
  .issued-password,
  .server-connection {
    display: grid;
    gap: 0.8rem;
  }
  form > button {
    justify-self: start;
  }
  .server-connection > button {
    justify-self: start;
  }
  label {
    display: grid;
    gap: 0.4rem;
    font-weight: 600;
  }
  .form-options {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 1rem;
  }
  .review-option {
    display: flex;
    align-items: center;
    font-weight: 400;
  }
  .permission-option {
    display: grid;
    gap: 0.2rem;
  }
  .permission-option p {
    padding-left: 1.3rem;
  }
  .permission-note,
  .credential-row p {
    font-size: 0.875rem;
  }
  .issued-password {
    border: 1px solid var(--line);
    border-radius: 0.75rem;
    padding: 1rem;
    background: var(--raised);
  }
  .password-actions,
  .credential-scopes {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
  }
  pre {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    font-size: 0.875rem;
  }
  input {
    min-width: 0;
  }
  .credential-list {
    display: grid;
    gap: 0.75rem;
  }
  .credential-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    padding-top: 0.9rem;
    border-top: 1px solid var(--line);
  }
  .credential-copy {
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .credential-copy h3 {
    font-size: 1rem;
  }
  .credential-row button {
    flex-shrink: 0;
  }
  .inactive-credentials summary {
    cursor: pointer;
    color: var(--muted);
  }
  .inactive-credentials .credential-list {
    margin-top: 0.6rem;
  }
  .error-text {
    color: var(--danger);
  }
  p {
    margin: 0;
    line-height: 1.5;
  }
  @media (max-width: 600px) {
    .form-options {
      grid-template-columns: minmax(0, 1fr);
    }
    .credential-row {
      align-items: flex-start;
      flex-wrap: wrap;
    }
    .integration-body {
      padding: 1rem;
    }
  }
</style>
