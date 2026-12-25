<script lang="ts">
  import Building2 from "@lucide/svelte/icons/building-2";
  import Check from "@lucide/svelte/icons/check";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Plus from "@lucide/svelte/icons/plus";
  import { onMount } from "svelte";
  import { api, ApiError } from "$lib/api/client";
  import type { WorkspaceMembership } from "$lib/api/types";
  import { switchWorkspace } from "$lib/stores/auth";
  import { notify } from "$lib/stores/toasts";
  import { t, tc } from "$lib/i18n";

  const ROLE_LABELS: Record<string, string> = {
    owner: t("owner"),
    admin: t("admin"),
    member: t("member"),
  };

  let workspaces = $state<WorkspaceMembership[]>([]);
  let loading = $state(true);
  let busy = $state("");
  let error = $state("");
  let name = $state("");
  let slug = $state("");
  const slugPattern = "[a-z0-9](?:[a-z0-9\\-]{0,78}[a-z0-9])?";

  onMount(() => void load());

  async function load(): Promise<void> {
    loading = true;
    error = "";
    try {
      workspaces = await api<WorkspaceMembership[]>("/identity/workspaces");
    } catch (reason) {
      error =
        reason instanceof Error
          ? reason.message
          : t("Workspaces could not be loaded.");
    } finally {
      loading = false;
    }
  }

  async function createWorkspace(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    busy = "create";
    error = "";
    try {
      const created = await api<WorkspaceMembership>("/identity/workspaces", {
        method: "POST",
        json: { name, slug: slug.trim() || null },
      });
      name = "";
      slug = "";
      notify(t("{name} is ready.", { name: created.name }), "positive");
      await load();
    } catch (reason) {
      error =
        reason instanceof ApiError
          ? reason.message
          : t("Workspace could not be created.");
    } finally {
      busy = "";
    }
  }

  async function openWorkspace(workspace: WorkspaceMembership): Promise<void> {
    if (workspace.current || busy) return;
    busy = `switch:${workspace.id}`;
    error = "";
    try {
      await switchWorkspace(workspace.id);
      workspaces = workspaces.map((value) => ({
        ...value,
        current: value.id === workspace.id,
      }));
      notify(t("Opened {name}.", { name: workspace.name }), "positive");
    } catch (reason) {
      error =
        reason instanceof Error
          ? reason.message
          : t("Workspace could not be opened.");
      await load();
    } finally {
      busy = "";
    }
  }
</script>

{#if error}<p class="form-error" role="alert">{error}</p>{/if}

<div class="workspace-grid">
  <section class="card workspace-card">
    <div class="section-heading">
      <span class="section-icon"><Building2 size={20} /></span>
      <div>
        <h2>{t("Your workspaces")}</h2>
        <p class="muted small-copy">
          {t(
            "Each workspace keeps its catalogue, capture queue, people, and AI configuration separate.",
          )}
        </p>
      </div>
    </div>
    {#if loading}
      <p class="empty-row">
        <LoaderCircle class="spin" size={16} />
        {t("Loading workspaces…")}
      </p>
    {:else}
      <div class="workspace-list">
        {#each workspaces as workspace (workspace.id)}
          <div class="workspace-row">
            <div>
              <strong>{workspace.name}</strong><span
                >{workspace.slug} · {ROLE_LABELS[workspace.role] ??
                  workspace.role}</span
              >
            </div>
            {#if workspace.current}
              <span class="status-pill positive"
                ><Check size={13} /> {tc("workspace", "Current")}</span
              >
            {:else}
              <button
                class="button small ghost"
                type="button"
                disabled={busy !== ""}
                onclick={() => openWorkspace(workspace)}
                >{#if busy === `switch:${workspace.id}`}<LoaderCircle
                    class="spin"
                    size={14}
                  />{/if}
                {t("Open")}</button
              >
            {/if}
          </div>
        {/each}
      </div>
    {/if}
  </section>

  <form class="card create-card" onsubmit={createWorkspace}>
    <div class="section-heading">
      <span class="section-icon"><Plus size={20} /></span>
      <div>
        <h2>{t("Create workspace")}</h2>
        <p class="muted small-copy">
          {t(
            "Starts with Pandary's default place types and searchable properties.",
          )}
        </p>
      </div>
    </div>
    <label class="field"
      ><span>{t("Name")}</span><input
        class="input"
        bind:value={name}
        maxlength="160"
        required
      /></label
    >
    <label class="field"
      ><span>{t("Address name")} <small>{t("optional")}</small></span><input
        class="input"
        bind:value={slug}
        maxlength="80"
        pattern={slugPattern}
        placeholder={t("Generated from the name")}
      /><small
        >{t(
          "Lowercase letters, numbers, and hyphens. Used only when choosing a workspace at sign-in.",
        )}</small
      ></label
    >
    <button class="button primary" type="submit" disabled={busy !== ""}>
      {#if busy === "create"}<LoaderCircle class="spin" size={15} />{/if}
      {t("Create workspace")}
    </button>
  </form>
</div>

<style>
  .workspace-grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 1rem;
    margin-bottom: 1rem;
  }
  .workspace-card,
  .create-card {
    display: grid;
    align-content: start;
    gap: 1rem;
    padding: 1.1rem;
  }
  /* Fields sit side by side when there is room; everything else spans. */
  .create-card {
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 17rem), 1fr));
    align-items: start;
  }
  .create-card > :not(.field) {
    grid-column: 1 / -1;
  }
  .create-card > .button {
    justify-self: start;
  }
  .section-heading {
    display: flex;
    align-items: center;
    justify-content: flex-start;
    gap: 0.75rem;
    margin: 0;
  }
  .section-heading h2,
  .section-heading p {
    margin: 0;
  }
  .section-icon {
    display: grid;
    flex: 0 0 2.5rem;
    width: 2.5rem;
    height: 2.5rem;
    place-items: center;
    border-radius: 0.72rem;
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .workspace-list {
    overflow: hidden;
    border: 1px solid var(--line);
    border-radius: 0.72rem;
  }
  .workspace-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.7rem;
    padding: 0.72rem 0.8rem;
  }
  .workspace-row + .workspace-row {
    border-top: 1px solid var(--line);
  }
  .workspace-row > div {
    display: grid;
    min-width: 0;
  }
  .workspace-row strong {
    font-size: 0.78rem;
  }
  .workspace-row span {
    color: var(--muted);
    font-size: 0.66rem;
  }
  .status-pill {
    display: inline-flex;
    align-items: center;
    gap: 0.25rem;
  }
  .empty-row {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin: 0;
    color: var(--muted);
  }
</style>
