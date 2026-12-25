<!--
  Requests: at the top of Review, everything that waits for an answer; on the page of a
  record, its own, with the last one that was done. Nothing shows when there are none.
-->
<script lang="ts">
  import { onMount, tick, untrack } from "svelte";
  import { resolve } from "$app/paths";
  import { api } from "$lib/api/client";
  import type { CatalogueRequest, CatalogueRequestList } from "$lib/api/types";
  import LoadError, { failureReason } from "$lib/components/LoadError.svelte";
  import RequestCard from "$lib/components/requests/RequestCard.svelte";
  import { changedMeanwhile } from "$lib/loans";
  import {
    answerRequest,
    dropRequest,
    notTakenBack,
    recordName,
  } from "$lib/requests";
  import { notify } from "$lib/stores/toasts";
  import { locale, t } from "$lib/i18n";

  interface Props {
    /** Only the requests of this record. */
    record?: { id: string; version: number };
    /** Something was done or taken back. */
    onanswer?: () => void | Promise<void>;
  }
  const { record, onanswer }: Props = $props();

  let items = $state.raw<CatalogueRequest[]>([]);
  let problem = $state("");
  let busyId = $state("");
  let latest = 0;

  const ready = $derived(items.filter(({ state }) => state === "ready"));
  const waiting = $derived(items.filter(({ state }) => state === "waiting"));
  const done = $derived(items.findLast(({ state }) => state === "done"));

  /** How many wait for a yes. */
  export const readyCount = (): number => ready.length;

  export async function load(): Promise<void> {
    const mine = ++latest;
    try {
      const read = await api<CatalogueRequestList>(
        record ? `/requests?node_id=${record.id}` : "/requests",
      );
      if (mine !== latest) return;
      [items, problem] = [read.items ?? [], ""];
    } catch (error) {
      if (mine === latest) problem = failureReason(error);
    }
  }

  let list = $state<HTMLElement>();
  async function answered(): Promise<void> {
    await Promise.all([load(), onanswer?.()]);
    await tick();
    // The pressed button went with its card.
    if (document.activeElement === document.body) list?.focus();
  }

  async function attempt(
    request: CatalogueRequest,
    work: () => Promise<unknown>,
    reason: (error: unknown) => string = changedMeanwhile,
  ): Promise<void> {
    if (busyId) return;
    busyId = request.id;
    try {
      await work();
    } catch (error) {
      notify(reason(error), "danger");
    } finally {
      busyId = "";
    }
    await answered();
  }

  const day = (value: string): string =>
    new Date(value).toLocaleDateString(locale(), {
      day: "numeric",
      month: "short",
      year: "numeric",
    });

  $effect(() => {
    void record?.id;
    void record?.version;
    untrack(() => void load());
  });

  // An assistant answers while the page is open in another tab.
  onMount(() => {
    const seen = (): void => {
      if (document.visibilityState === "visible" && !busyId) void load();
    };
    document.addEventListener("visibilitychange", seen);
    return () => document.removeEventListener("visibilitychange", seen);
  });
</script>

{#snippet line(request: CatalogueRequest)}
  <li>
    <span class="what">
      {#if request.words}<span class="words">“{request.words}”</span
        >{:else if request.arriving}<span>{t("Still arriving")}</span
        >{:else}<span>{t("A recording without words yet")}</span>{/if}
      <small
        >{#if !record}<a
            href={resolve("/catalogue/[id]", { id: request.record.id })}
            >{recordName(request.record)}</a
          >{/if}{record ? "" : ", "}{day(request.created_at)}{request.feedback
          ? `. ${request.feedback}`
          : ""}</small
      >
    </span>
    <button
      class="button ghost small"
      type="button"
      disabled={Boolean(busyId)}
      onclick={() => void attempt(request, () => dropRequest(request))}
      >{t("Drop")}</button
    >
  </li>
{/snippet}

{#if problem && !items.length}
  <LoadError
    message={t("Could not load requests.")}
    reason={problem}
    onretry={() => void load()}
  />
{:else if ready.length || waiting.length || (record && done)}
  <section
    class="requests"
    aria-label={t("Requests")}
    bind:this={list}
    tabindex="-1"
  >
    {#each ready as request (`${request.id}:${request.version}`)}
      <RequestCard {request} here={Boolean(record)} onchange={answered} />
    {/each}
    {#if waiting.length}
      <details class="card" open={Boolean(record)}>
        <summary
          >{t(
            "{count, plural, one {# request waits for your assistant} other {# requests wait for your assistant}}",
            { count: waiting.length },
          )}</summary
        >
        <ul>
          {#each waiting as request (request.id)}{@render line(request)}{/each}
        </ul>
      </details>
    {/if}
    {#if record && done && !ready.length}
      <p class="done">
        <span
          >{done.plan?.summary ?? t("A request was done.")}
          <small
            >{t("Done {date}", {
              date: day(done.answered_at ?? done.created_at),
            })}</small
          ></span
        >
        {#if done.can_undo}<button
            class="button ghost small"
            type="button"
            disabled={Boolean(busyId)}
            onclick={() =>
              void attempt(
                done,
                () => answerRequest(done, "undo"),
                notTakenBack,
              )}>{t("Undo")}</button
          >{/if}
      </p>
    {/if}
  </section>
{/if}

<style>
  .requests {
    display: grid;
    gap: 0.8rem;
    margin-bottom: 1.2rem;
  }
  details {
    padding: 0;
  }
  summary {
    padding: 0.8rem 1.1rem;
    cursor: pointer;
  }
  ul {
    margin: 0;
    padding: 0;
    list-style: none;
  }
  li,
  .done {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
  }
  li {
    padding: 0.6rem 0.8rem 0.6rem 1.1rem;
    border-top: 1px solid var(--line);
  }
  .done {
    margin: 0;
  }
  .what {
    display: grid;
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .words {
    display: -webkit-box;
    overflow: hidden;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
  }
  small {
    color: var(--muted);
  }
  small a {
    text-decoration: underline;
    text-underline-offset: 0.18em;
  }
</style>
