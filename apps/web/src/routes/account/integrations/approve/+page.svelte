<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import { onMount } from "svelte";
  import { api } from "$lib/api/client";
  import PageHeader from "$lib/components/PageHeader.svelte";
  import {
    integrationDate,
    integrationPermissions,
    type IntegrationApprovalRequest,
    type IntegrationDecision,
  } from "$lib/integrations";
  import { authState } from "$lib/stores/auth";
  import { t } from "$lib/i18n";

  let code = $state("");
  let request = $state<IntegrationApprovalRequest | null>(null);
  let result = $state<IntegrationDecision | null>(null);
  let loading = $state(false);
  let deciding = $state(false);
  let error = $state("");
  let now = $state(Date.now());
  let disposed = false;
  let generation = 0;
  const session = $derived(
    $authState.status === "authenticated" ? $authState.session : null,
  );
  const workspaceMismatch = $derived(
    request?.workspace_slug != null &&
      request.workspace_slug !== session?.workspace.slug,
  );
  const expired = $derived(
    request?.status === "pending" && Date.parse(request.expires_at) <= now,
  );
  const REQUEST_STATUS: Record<string, string> = {
    pending: t("pending"),
    approved: t("approved"),
    denied: t("denied"),
    expired: t("expired"),
    revoked: t("revoked"),
  };

  function identity(): string {
    return session
      ? `${session.account_id}:${session.workspace_id}:${session.session_id}`
      : "anonymous";
  }
  function headers(): Record<string, string> {
    return session ? { "X-Pandary-Workspace-Id": session.workspace_id } : {};
  }
  onMount(() => {
    code = new URLSearchParams(location.search).get("code") ?? "";
    if (code) void lookup();
    const timer = window.setInterval(() => (now = Date.now()), 1000);
    return () => {
      disposed = true;
      window.clearInterval(timer);
    };
  });

  async function lookup(event?: SubmitEvent): Promise<void> {
    event?.preventDefault();
    if (loading || deciding || disposed) return;
    const normalized = code.replace(/[\s-]/g, "").toUpperCase();
    if (!/^[A-Z0-9]{12}$/.test(normalized)) {
      error = t("Enter the 12-character code shown in your terminal.");
      return;
    }
    const owner = identity();
    const currentGeneration = ++generation;
    const current = () =>
      !disposed && owner === identity() && currentGeneration === generation;
    loading = true;
    error = "";
    request = null;
    result = null;
    try {
      const value = await api<IntegrationApprovalRequest>(
        `/integration-authorizations/${encodeURIComponent(normalized)}`,
        { headers: headers() },
      );
      if (!current()) return;
      request = value;
      code = value.user_code;
      now = Date.now();
    } catch (failure) {
      if (current())
        error =
          failure instanceof Error
            ? failure.message
            : t("Could not load the approval request.");
    } finally {
      if (current()) loading = false;
    }
  }

  async function decide(approve: boolean): Promise<void> {
    if (
      !request ||
      deciding ||
      loading ||
      disposed ||
      expired ||
      request.status !== "pending"
    )
      return;
    if (approve && workspaceMismatch) return;
    const owner = identity();
    const current = () => !disposed && owner === identity();
    deciding = true;
    error = "";
    try {
      const value = await api<IntegrationDecision>(
        `/integration-authorizations/${encodeURIComponent(request.user_code)}/decide`,
        { method: "POST", headers: headers(), json: { approve } },
      );
      if (!current()) return;
      result = value;
      request = { ...request, status: value.status };
    } catch (failure) {
      if (current())
        error =
          failure instanceof Error
            ? failure.message
            : t(
                "Could not save your decision. Reload the request before trying again.",
              );
    } finally {
      if (current()) deciding = false;
    }
  }
</script>

<PageHeader
  title={t("Connect an MCP client")}
  description={t("Approve access to your Pandary workspace.")}
/>
<section class="card approval-card">
  <div class="approval-body">
    <form onsubmit={lookup} aria-label={t("Find an approval request")}>
      <label
        >{t("Approval code")}<input
          bind:value={code}
          class="input"
          maxlength="20"
          autocomplete="off"
          spellcheck="false"
          autocapitalize="characters"
          placeholder="XXXX-XXXX-XXXX"
          disabled={loading || deciding}
        /></label
      ><button class="button" type="submit" disabled={loading || deciding}
        >{#if loading}<LoaderCircle size={18} class="spin" />{/if}{request
          ? t("Reload request")
          : t("Find request")}</button
      >
    </form>
    {#if error}<p class="error-text" role="alert">{error}</p>{/if}
    {#if result?.status === "approved"}
      <div class="decision-result" role="status">
        <Check size={24} />
        <div>
          <h2>{t("{name} is connected", { name: request?.name })}</h2>
          <p>
            {t(
              "Return to your terminal to finish saving the credential. You can revoke it from your account page.",
            )}
          </p>
        </div>
      </div>
    {:else if result?.status === "denied"}<p role="status">
        {t("Request declined. No app password was activated.")}
      </p>
    {:else if request}
      <div class="approval-request">
        <h2>{request.name}</h2>
        <p class="approval-code">{request.user_code}</p>
        <p>
          {t(
            "Approve only if you just started this login yourself. Compare this code with the one in your terminal.",
          )}
        </p>
        <dl>
          <div>
            <dt>{t("Account")}</dt>
            <dd>{session?.account.email}</dd>
          </div>
          <div>
            <dt>{t("Workspace")}</dt>
            <dd>{session?.workspace.name}</dd>
          </div>
          <div>
            <dt>{t("Password lifetime")}</dt>
            <dd>
              {t("{days, plural, one {# day} other {# days}}", {
                days: request.expires_in_days,
              })}
            </dd>
          </div>
          <div>
            <dt>{t("Approval expires")}</dt>
            <dd>{integrationDate(request.expires_at)}</dd>
          </div>
        </dl>
        <ul class="permission-list">
          {#each request.scopes as scope (scope)}<li>
              <strong>{integrationPermissions[scope].label}</strong><span
                class="muted">{integrationPermissions[scope].description}</span
              >
            </li>{/each}
        </ul>
        <p class="muted">
          {t("Access remains limited by your account's permissions.")}
        </p>
        {#if workspaceMismatch}<p class="error-text" role="alert">
            {t(
              "This client requested workspace “{workspaceSlug}”. Switch to that workspace, then reload the request.",
              { workspaceSlug: request.workspace_slug },
            )}
          </p>{/if}
        {#if expired || request.status === "expired"}<p role="status">
            {t("This request expired. Start a new login in your terminal.")}
          </p>
        {:else if request.status === "approved"}<p role="status">
            {t(
              "This request has already been approved. Return to your terminal.",
            )}
          </p>
        {:else if request.status !== "pending"}<p role="status">
            {t(
              "This request is {status}. Start a new login in your terminal.",
              { status: REQUEST_STATUS[request.status] ?? request.status },
            )}
          </p>
        {:else}<div class="decision-actions">
            <button
              class="button primary"
              disabled={deciding || workspaceMismatch}
              onclick={() => void decide(true)}
              >{#if deciding}<LoaderCircle
                  size={18}
                  class="spin"
                />{:else}<Check size={18} />{/if}{t("Approve access")}</button
            ><button
              class="button"
              disabled={deciding}
              onclick={() => void decide(false)}
              ><X size={18} />{t("Decline")}</button
            >
          </div>{/if}
      </div>
    {/if}
  </div>
</section>

<style>
  .approval-card {
    max-width: 44rem;
  }
  .approval-body,
  .approval-request {
    display: grid;
    gap: 1rem;
  }
  .approval-body {
    padding: 1.5rem;
  }
  form {
    display: flex;
    align-items: flex-end;
    flex-wrap: wrap;
    gap: 0.75rem;
  }
  label {
    display: grid;
    gap: 0.4rem;
    font-weight: 600;
    flex: 1;
    min-width: 12rem;
  }
  .approval-code {
    font-family: monospace;
    font-size: clamp(1.3rem, 5vw, 1.8rem);
    letter-spacing: 0.08em;
  }
  dl {
    display: grid;
    gap: 0.65rem;
  }
  dl div {
    display: grid;
    grid-template-columns: 9rem minmax(0, 1fr);
    gap: 0.5rem;
  }
  dt {
    color: var(--muted);
  }
  dd {
    margin: 0;
    overflow-wrap: anywhere;
  }
  .permission-list {
    display: grid;
    gap: 0.8rem;
    padding-left: 1.25rem;
  }
  .permission-list span {
    display: block;
  }
  .decision-actions,
  .decision-result {
    display: flex;
    flex-wrap: wrap;
    gap: 0.75rem;
  }
  .decision-result {
    flex-wrap: nowrap;
  }
  .decision-result :global(svg) {
    flex-shrink: 0;
  }
  .error-text {
    color: var(--danger);
  }
  p {
    margin: 0;
    line-height: 1.5;
  }
  h2 {
    overflow-wrap: anywhere;
  }
  @media (max-width: 600px) {
    .approval-body {
      padding: 1rem;
    }
    dl div {
      grid-template-columns: minmax(0, 1fr);
      gap: 0.15rem;
    }
  }
</style>
