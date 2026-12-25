<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import ChevronsUpDown from "@lucide/svelte/icons/chevrons-up-down";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import { onMount } from "svelte";
  import { api } from "$lib/api/client";
  import type { WorkspaceMembership } from "$lib/api/types";
  import { authState, switchWorkspace } from "$lib/stores/auth";
  import { notify } from "$lib/stores/toasts";
  import { t } from "$lib/i18n";

  let workspaces = $state<WorkspaceMembership[]>([]);
  let loading = $state(true);
  let switching = $state("");
  let picker: HTMLDetailsElement | undefined = $state();
  const ROLES: Record<string, string> = {
    owner: t("owner"),
    admin: t("admin"),
    member: t("member"),
  };

  onMount(() => void load());

  $effect(() => {
    if ($authState.status !== "authenticated" || workspaces.length === 0)
      return;
    const activeWorkspaceId = $authState.session.workspace_id;
    if (
      workspaces.some(
        (workspace) =>
          workspace.current !== (workspace.id === activeWorkspaceId),
      )
    ) {
      workspaces = workspaces.map((workspace) => ({
        ...workspace,
        current: workspace.id === activeWorkspaceId,
      }));
    }
  });

  async function load(): Promise<void> {
    if ($authState.status !== "authenticated") return;
    loading = true;
    try {
      workspaces = await api<WorkspaceMembership[]>("/identity/workspaces");
    } catch (reason) {
      notify(
        reason instanceof Error
          ? reason.message
          : t("Workspaces could not be loaded."),
        "danger",
      );
    } finally {
      loading = false;
    }
  }

  async function choose(workspace: WorkspaceMembership): Promise<void> {
    if (workspace.current || switching) return;
    switching = workspace.id;
    try {
      await switchWorkspace(workspace.id);
      picker?.removeAttribute("open");
      workspaces = workspaces.map((value) => ({
        ...value,
        current: value.id === workspace.id,
      }));
      notify(t("Opened {name}.", { name: workspace.name }), "positive");
    } catch (reason) {
      notify(
        reason instanceof Error
          ? reason.message
          : t("Workspace could not be opened."),
        "danger",
      );
      await load();
    } finally {
      switching = "";
    }
  }
</script>

{#if $authState.status === "authenticated"}
  <details class="workspace-picker" bind:this={picker}>
    <!-- The name repeats what is shown, so speech and sight agree. -->
    <summary
      aria-label={t("Choose workspace, {name}", {
        name: $authState.session.workspace.name,
      })}
    >
      <span class="workspace-copy">
        <small>{t("Workspace")}</small>
        <strong>{$authState.session.workspace.name}</strong>
      </span>
      {#if loading}<LoaderCircle class="spin" size={15} />{:else}<ChevronsUpDown
          size={15}
        />{/if}
    </summary>
    <div class="workspace-menu" aria-label={t("Available workspaces")}>
      {#if workspaces.length === 0 && !loading}
        <p>{t("Workspace list unavailable.")}</p>
        <button class="button small ghost" type="button" onclick={load}
          >{t("Try again")}</button
        >
      {:else}
        {#each workspaces as workspace (workspace.id)}
          <button
            class:current={workspace.current}
            class="workspace-option"
            type="button"
            disabled={workspace.current || switching !== ""}
            onclick={() => choose(workspace)}
          >
            <span
              ><strong>{workspace.name}</strong><small
                >{workspace.slug} · {ROLES[workspace.role] ??
                  workspace.role}</small
              ></span
            >
            {#if workspace.current}<Check
                size={15}
              />{:else if switching === workspace.id}<LoaderCircle
                class="spin"
                size={15}
              />{/if}
          </button>
        {/each}
      {/if}
    </div>
  </details>
{/if}

<style>
  .workspace-picker {
    position: relative;
    margin: 0 0.75rem 0.55rem;
  }
  summary {
    display: flex;
    min-width: 0;
    align-items: center;
    justify-content: space-between;
    gap: 0.5rem;
    padding: 0.62rem 0.7rem;
    border: 1px solid var(--line);
    border-radius: 0.72rem;
    background: var(--raised);
    cursor: pointer;
    list-style: none;
  }
  summary::-webkit-details-marker {
    display: none;
  }
  summary:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  .workspace-copy,
  .workspace-option span {
    display: grid;
    min-width: 0;
  }
  .workspace-copy small,
  .workspace-option small {
    color: var(--muted);
    font-size: 0.62rem;
  }
  .workspace-copy strong,
  .workspace-option strong {
    overflow: hidden;
    font-size: 0.75rem;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .workspace-menu {
    position: absolute;
    z-index: 20;
    top: calc(100% + 0.35rem);
    left: 0;
    display: grid;
    /* The sidebar clips anything wider than the picker itself. */
    width: 100%;
    overflow: hidden;
    border: 1px solid var(--line);
    border-radius: 0.8rem;
    background: var(--paper);
    box-shadow: var(--shadow-sm);
  }
  .workspace-menu p {
    margin: 0;
    padding: 0.8rem;
    color: var(--muted);
    font-size: 0.72rem;
  }
  .workspace-menu > .button {
    margin: 0 0.7rem 0.7rem;
  }
  .workspace-option {
    display: flex;
    width: 100%;
    align-items: center;
    justify-content: space-between;
    gap: 0.7rem;
    padding: 0.68rem 0.75rem;
    border: 0;
    border-bottom: 1px solid var(--line);
    background: transparent;
    color: inherit;
    cursor: pointer;
    text-align: left;
  }
  .workspace-option:last-child {
    border-bottom: 0;
  }
  .workspace-option:hover:not(:disabled),
  .workspace-option.current {
    background: var(--accent-wash);
  }
  .workspace-option:disabled {
    color: inherit;
    cursor: default;
  }
  :global(.sidebar-collapsed) .workspace-picker {
    display: none;
  }
</style>
