<!--
  Links that work now, on one record or in the whole workspace. A record that is not
  shared shows nothing, but a failed read does, so nobody takes silence for "not shared".
-->
<script lang="ts">
  import Link2 from "@lucide/svelte/icons/link-2";
  import { onDestroy, onMount } from "svelte";
  import { resolve } from "$app/paths";
  import { api, ApiError } from "$lib/api/client";
  import type { ShareLink, ShareLinkList } from "$lib/api/types";
  import LoadError, { failureReason } from "$lib/components/LoadError.svelte";
  import { confirmAction } from "$lib/confirm.svelte";
  import { shareOpened, shareUntil } from "$lib/shareLinks";
  import { notify } from "$lib/stores/toasts";
  import Rich from "$lib/components/Rich.svelte";
  import { rich, t } from "$lib/i18n";

  interface Props {
    /** Only this record's links; without it, the workspace's. */
    recordId?: string;
    canStop: boolean;
  }

  const { recordId, canStop }: Props = $props();

  let links = $state<ShareLink[] | null>(null);
  let problem = $state("");
  let stopping = $state("");
  let request = 0;

  onMount(() => void load());
  onDestroy(() => {
    request += 1;
  });

  async function load(): Promise<void> {
    const current = ++request;
    try {
      const { items } = await api<ShareLinkList>(
        recordId
          ? `/share-links?node_id=${encodeURIComponent(recordId)}`
          : "/share-links",
      );
      if (current !== request) return;
      links = items;
      problem = "";
    } catch (error) {
      if (current === request) problem = failureReason(error);
    }
  }

  async function stop(link: ShareLink): Promise<void> {
    const sure = await confirmAction({
      title: t("Stop this link?"),
      body: t(
        "It stops working for everybody who has it. To share again, make a new one.",
      ),
      confirm: t("Stop link"),
      tone: "danger",
    });
    if (!sure) return;
    stopping = link.id;
    try {
      await api<void>(`/share-links/${encodeURIComponent(link.id)}`, {
        method: "DELETE",
      });
      notify(t("The link no longer works."), "positive");
    } catch (error) {
      // One that ended by itself is as good as stopped.
      if (!(error instanceof ApiError && error.status === 404))
        notify(
          t("The link still works: {error}", { error: failureReason(error) }),
          "danger",
        );
    } finally {
      stopping = "";
      void load();
    }
  }
</script>

{#snippet actions(link: ShareLink)}
  {#if canStop}<button
      class="button small"
      type="button"
      disabled={Boolean(stopping)}
      onclick={() => void stop(link)}>{t("Stop")}</button
    >{/if}
{/snippet}

{#if recordId}
  {#if problem}
    <div class="problem">
      <LoadError
        message={t("Could not load whether this record is shared.")}
        reason={problem}
        onretry={() => void load()}
      />
    </div>
  {:else if links?.length}
    <section class="card on-record" aria-label={t("Shared")}>
      <Link2 size={18} />
      <ul>
        {#each links as shared (shared.id)}
          <li>
            <p>
              {t("Shared by link until {expiresAt}", {
                expiresAt: shareUntil(shared.expires_at),
              })}
              <small>{shareOpened(shared)}</small>
            </p>
            {@render actions(shared)}
          </li>
        {/each}
      </ul>
    </section>
  {/if}
{:else}
  <section class="card all" aria-labelledby="share-links-title">
    <header>
      <h2 id="share-links-title">{t("Shared links")}</h2>
      <p>
        {t(
          "Records that anybody with a link can see. Make one with Share on a record.",
        )}
      </p>
    </header>
    {#if problem}
      <LoadError
        message={t("Could not load shared links.")}
        reason={problem}
        stale={links !== null}
        onretry={() => void load()}
      />
    {/if}
    {#if links?.length}
      <ul>
        {#each links as shared (shared.id)}
          <li>
            <p>
              <Rich
                parts={rich("<link>{title}</link> until {expiresAt}", {
                  title: shared.title || t("Unnamed record"),
                  expiresAt: shareUntil(shared.expires_at),
                })}
                >{#snippet link(text)}<a
                    href={resolve(`/catalogue/${shared.node_id}`)}>{text}</a
                  >{/snippet}</Rich
              >
              <small
                >{shared.created_by
                  ? `${t("Made by {createdBy}.", { createdBy: shared.created_by })} `
                  : ""}{shareOpened(shared)}</small
              >
            </p>
            {@render actions(shared)}
          </li>
        {/each}
      </ul>
    {:else if links && !problem}
      <p>{t("Nothing is shared at the moment.")}</p>
    {/if}
  </section>
{/if}

<style>
  ul {
    display: grid;
    margin: 0;
    padding: 0;
    list-style: none;
  }
  li {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
    padding: 0.55rem 0;
  }
  li + li {
    border-top: 1px solid var(--line);
  }
  p {
    margin: 0;
    overflow-wrap: anywhere;
  }
  small {
    display: block;
    margin-top: 0.1rem;
    color: var(--muted);
  }
  a {
    font-weight: 600;
    text-decoration: underline;
    text-underline-offset: 0.18em;
  }
  .problem,
  .on-record {
    margin-bottom: 1.2rem;
  }
  .on-record {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr);
    align-items: center;
    gap: 0.75rem;
    padding: 0.15rem 0.9rem;
  }
  .all {
    display: grid;
    gap: 0.9rem;
    margin-top: 1rem;
    padding: 1.2rem;
  }
  h2 {
    margin: 0;
    font-size: 1.05rem;
  }
  header p {
    margin-top: 0.25rem;
    color: var(--muted);
    font-size: 0.83rem;
  }
</style>
