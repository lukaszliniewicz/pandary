<script lang="ts">
  import ArrowRight from "@lucide/svelte/icons/arrow-right";
  import BookOpen from "@lucide/svelte/icons/book-open";
  import Box from "@lucide/svelte/icons/box";
  import CalendarClock from "@lucide/svelte/icons/calendar-clock";
  import ShoppingCart from "@lucide/svelte/icons/shopping-cart";
  import Camera from "@lucide/svelte/icons/camera";
  import CheckCircle2 from "@lucide/svelte/icons/check-circle-2";
  import Clock3 from "@lucide/svelte/icons/clock-3";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Mic from "@lucide/svelte/icons/mic";
  import PackageOpen from "@lucide/svelte/icons/package-open";
  import Plus from "@lucide/svelte/icons/plus";
  import Sparkles from "@lucide/svelte/icons/sparkles";
  import TriangleAlert from "@lucide/svelte/icons/triangle-alert";
  import { resolve } from "$app/paths";
  import { onDestroy, onMount } from "svelte";
  import { api, mediaUrl } from "$lib/api/client";
  import type {
    CatalogueResponse,
    CatalogueResult,
    DueList,
    JobSummary,
    ReviewInbox,
    StockList,
  } from "$lib/api/types";
  import PageHeader from "$lib/components/PageHeader.svelte";
  import { localToday } from "$lib/dueDates";
  import { recordTitle } from "$lib/recordTitle";
  import { locale, t } from "$lib/i18n";
  import { kindName } from "$lib/i18n/builtInNames";

  const RECORD_STATES: Record<string, string> = {
    captured: t("captured"),
    enriching: t("enriching"),
    ready: t("ready"),
    needs_review: t("needs review"),
    archived: t("archived"),
    active: t("active"),
    deleted: t("deleted"),
  };

  let recent: CatalogueResult[] = $state([]);
  let summary = $state<JobSummary | null>(null);
  /** Pending AI suggestions across the workspace, not only a loaded page. */
  let suggestionCount = $state(0);
  let due = $state<DueList | null>(null);
  let toBuy = $state(0);
  let loading = $state(true);
  let loadError = $state("");
  let disposed = false;

  onDestroy(() => {
    disposed = true;
  });

  const active = $derived(summary?.active ?? 0);
  const waitingExternal = $derived(summary?.waiting_external ?? 0);
  const failed = $derived(summary?.failed ?? 0);
  const queueStatus = $derived(
    failed
      ? t("Attention")
      : waitingExternal
        ? t("Waiting")
        : active
          ? t("Working")
          : t("All clear"),
  );
  const dueCopy = $derived.by(() => {
    const overdue = due?.overdue ?? 0;
    const ahead = (due?.total ?? 0) - overdue;
    if (!overdue)
      return {
        title: t("{ahead, number} due in the next two months", { ahead }),
        detail: t("Warranties, expiry, service and loans."),
      };
    return {
      title: t("{overdue, number} overdue", { overdue }),
      detail: ahead
        ? t("{ahead, number} due in the next two months.", { ahead })
        : t("Expired, not back yet, or waiting for a service."),
    };
  });
  /** "14 runs since 1 Dec, from “Passive processing”." */
  const waitingCopy = $derived.by(() => {
    if (!summary || !waitingExternal) return "";
    const count = waitingExternal;
    const since = summary.oldest_waiting_external_at
      ? formatDay(summary.oldest_waiting_external_at)
      : null;
    const profiles = summary.waiting_external_profiles;
    const name =
      profiles.length === 1 && profiles[0]?.profile_name
        ? profiles[0].profile_name
        : null;
    const profileCount = profiles.length > 1 ? profiles.length : null;
    if (since && name)
      return t(
        "{count, plural, one {# run since {since}, from “{name}”. It continues} other {# runs since {since}, from “{name}”. They continue}} once an agent claims the work through the API or MCP.",
        { count, since, name },
      );
    if (since && profileCount)
      return t(
        "{count, plural, one {# run since {since}, from {profiles} passive profiles. It continues} other {# runs since {since}, from {profiles} passive profiles. They continue}} once an agent claims the work through the API or MCP.",
        { count, since, profiles: profileCount },
      );
    if (since)
      return t(
        "{count, plural, one {# run since {since}. It continues} other {# runs since {since}. They continue}} once an agent claims the work through the API or MCP.",
        { count, since },
      );
    if (name)
      return t(
        "{count, plural, one {# run, from “{name}”. It continues} other {# runs, from “{name}”. They continue}} once an agent claims the work through the API or MCP.",
        { count, name },
      );
    if (profileCount)
      return t(
        "{count, plural, one {# run, from {profiles} passive profiles. It continues} other {# runs, from {profiles} passive profiles. They continue}} once an agent claims the work through the API or MCP.",
        { count, profiles: profileCount },
      );
    return t(
      "{count, plural, one {# run. It continues} other {# runs. They continue}} once an agent claims the work through the API or MCP.",
      { count },
    );
  });

  function formatDay(value: string): string {
    const date = new Date(value);
    const sameYear = date.getFullYear() === new Date().getFullYear();
    return date.toLocaleDateString(locale(), {
      day: "numeric",
      month: "short",
      ...(sameYear ? {} : { year: "numeric" }),
    });
  }

  const captureModes = [
    {
      href: "/capture?mode=thing",
      title: t("Add a thing"),
      description: t("Photograph it, say what you know, and move on."),
      icon: Camera,
    },
    {
      href: "/capture?mode=container",
      title: t("Label a container"),
      description: t("Create a box, shelf, drawer, cabinet, or anything else."),
      icon: Box,
    },
    {
      href: "/capture?mode=book",
      title: t("Add a book"),
      description: t("Enter an ISBN or let Pandary identify the cover."),
      icon: BookOpen,
    },
  ] as const;

  onMount(() => void load());

  async function load(): Promise<void> {
    loading = true;
    loadError = "";
    try {
      const [catalogue, jobSummary, inbox, dates, stock] = await Promise.all([
        api<CatalogueResponse>("/catalogue?limit=8"),
        api<JobSummary>("/jobs/summary"),
        // One row is enough: the inbox counts every pending suggestion.
        api<ReviewInbox>("/review?limit=1"),
        // The counts cover every date, not only the first one.
        api<DueList>(`/catalogue/due?today=${localToday()}&limit=1`),
        api<StockList>("/catalogue/stock?limit=1"),
      ]);
      if (disposed) return;
      recent = catalogue.results;
      summary = jobSummary;
      suggestionCount = inbox.pending_count ?? inbox.proposals.length;
      due = dates;
      toBuy = stock.total_to_buy;
    } catch {
      if (!disposed) loadError = t("Could not load your catalogue. Try again.");
    } finally {
      if (!disposed) loading = false;
    }
  }
</script>

<PageHeader
  title={t("Put it somewhere. Find it later.")}
  description={t(
    "Capture the useful truth now. Pandary can classify, enrich, and tidy it up in the background.",
  )}
>
  <a class="button primary" href={resolve("/capture")}
    ><Plus size={17} /> {t("Capture")}</a
  >
</PageHeader>

<section class="capture-grid" aria-labelledby="capture-heading">
  <h2 class="visually-hidden" id="capture-heading">{t("Quick capture")}</h2>
  {#each captureModes as mode (mode.href)}
    {@const Icon = mode.icon}
    <a class="capture-card card" href={resolve(mode.href)}
      ><span class="capture-icon"><Icon size={23} /></span><span
        class="capture-copy"
        ><strong>{mode.title}</strong><small>{mode.description}</small></span
      ><ArrowRight class="capture-arrow" size={18} /></a
    >
  {/each}
</section>

{#if loading}
  <section class="card dashboard-loading">
    <LoaderCircle class="spin" size={22} />
    {t("Opening your catalogue…")}
  </section>
{:else if loadError}
  <section class="card ready-card">
    <div>
      <p role="alert">{loadError}</p>
      <button class="button" type="button" onclick={() => void load()}
        >{t("Try again")}</button
      >
    </div>
  </section>
{:else if recent.length === 0}
  <div class="two-column home-lower">
    <section class="card ready-card">
      <div class="ready-illustration" aria-hidden="true">
        <PackageOpen size={30} />
      </div>
      <div>
        <p class="eyebrow">{t("Ready when you are")}</p>
        <h2>{t("Your catalogue is empty")}</h2>
        <p class="muted">
          {t(
            "Start with one loose object or one box. A name, photo, voice note, or location is enough; nothing needs to be classified first.",
          )}
        </p>
        <a class="button small" href={resolve("/capture")}
          ><Camera size={16} /> {t("Open capture")}</a
        ><a class="button small ghost" href={resolve("/capture?input=voice")}
          ><Mic size={16} /> {t("Speak a note")}</a
        >
      </div>
    </section>
    {@render QueueCard()}
  </div>
{:else}
  <div class="dashboard-grid home-lower">
    <section class="card recent-card">
      <div class="card-header">
        <div>
          <h2>{t("Recently touched")}</h2>
          <p class="muted small-copy">
            {t("Arrival order is a perfectly good organising system.")}
          </p>
        </div>
        <a class="button small ghost" href={resolve("/catalogue")}
          >{t("Open Find")} <ArrowRight size={15} /></a
        >
      </div>
      <div class="recent-grid">
        {#each recent as item (item.id)}<a
            class="recent-item"
            href={resolve("/catalogue/[id]", { id: item.id })}
            ><span class="recent-media"
              >{#if item.representative_media_id}<img
                  src={mediaUrl(item.representative_media_id, "thumbnail")}
                  alt=""
                />{:else if item.kind.key === "book"}<BookOpen
                  size={20}
                />{:else}<PackageOpen size={20} />{/if}</span
            ><span
              ><strong>{recordTitle(item.title, item.kind.display_name)}</strong
              ><small
                >{kindName(item.kind.display_name)} · {RECORD_STATES[
                  item.record_state
                ] ?? item.record_state.replaceAll("_", " ")}</small
              ></span
            ></a
          >{/each}
      </div>
    </section>
    <aside class="dashboard-aside">
      {@render QueueCard()}
      <section class="card attention-card">
        <div class="attention-row">
          <span class:warning={suggestionCount > 0} class="attention-icon"
            >{#if suggestionCount}<Sparkles size={19} />{:else}<CheckCircle2
                size={19}
              />{/if}</span
          >
          <div>
            <strong
              >{suggestionCount
                ? t(
                    "{suggestionCount, plural, one {# AI suggestion} other {# AI suggestions}}",
                    { suggestionCount },
                  )
                : t("Review queue clear")}</strong
            ><small
              >{suggestionCount
                ? t("Nothing changes silently.")
                : t("No decisions waiting.")}</small
            >
          </div>
          {#if suggestionCount}<a
              href={resolve("/review")}
              aria-label={t("Review the suggestions")}
              title={t("Review the suggestions")}><ArrowRight size={17} /></a
            >{/if}
        </div>
        {#if due?.total}<div class="attention-row">
            <span class="attention-icon" class:danger={due.overdue > 0}
              ><CalendarClock size={19} /></span
            >
            <div>
              <strong>{dueCopy.title}</strong><small>{dueCopy.detail}</small>
            </div>
            <a
              href={resolve("/due")}
              aria-label={t("See what is coming up")}
              title={t("See what is coming up")}><ArrowRight size={17} /></a
            >
          </div>{/if}
        {#if toBuy}<div class="attention-row">
            <span class="attention-icon"><ShoppingCart size={19} /></span>
            <div>
              <strong
                >{t("{toBuy, plural, one {# thing} other {# things}} to buy", {
                  toBuy,
                })}</strong
              ><small>{t("Running low, or put on the list.")}</small>
            </div>
            <a
              href={resolve("/shopping")}
              aria-label={t("Open the shopping list")}
              title={t("Open the shopping list")}><ArrowRight size={17} /></a
            >
          </div>{/if}
        {#if failed}<div class="attention-row">
            <span class="attention-icon danger"
              ><TriangleAlert size={19} /></span
            >
            <div>
              <strong
                >{t("{failed, plural, one {# job} other {# jobs}} failed", {
                  failed,
                })}</strong
              ><small>{t("Inspect and retry from Activity.")}</small>
            </div>
            <a
              href={resolve("/activity")}
              aria-label={t("Open Activity")}
              title={t("Open Activity")}><ArrowRight size={17} /></a
            >
          </div>{/if}
      </section>
    </aside>
  </div>
{/if}

{#snippet QueueCard()}
  <section class="card queue-card">
    <div class="card-header">
      <div>
        <h2>{t("Processing")}</h2>
        <p class="muted small-copy">
          {t("The queue drains quickly whenever the server is available.")}
        </p>
      </div>
      <span
        class:positive={!failed && !waitingExternal}
        class:warning={Boolean(failed || waitingExternal)}
        class="status-pill">{queueStatus}</span
      >
    </div>
    <div class="queue-summary" class:compact={waitingExternal > 0}>
      <span class="queue-number">{active}</span>
      <div>
        <strong
          >{active
            ? t("Working in the background")
            : t("Nothing running")}</strong
        >
        <p class="muted small-copy">
          {active
            ? t(
                "{active, plural, one {# run} other {# runs}} queued or running here.",
                { active },
              )
            : t("New photos and captures start processing as they arrive.")}
        </p>
      </div>
    </div>
    {#if waitingExternal}
      <div class="queue-summary compact">
        <span class="queue-number warning">{waitingExternal}</span>
        <div>
          <strong>{t("Waiting for an outside agent")}</strong>
          <p class="muted small-copy">{waitingCopy}</p>
        </div>
      </div>
    {/if}
    {#if waitingExternal}<a
        class="queue-link"
        href={resolve("/activity?state=waiting_external")}
        ><Clock3 size={14} />
        {t("See the waiting runs")}
        <ArrowRight size={14} /></a
      >{:else if active || failed}<a
        class="queue-link"
        href={resolve("/activity")}
        ><Clock3 size={14} />
        {t("Open queue ledger")}
        <ArrowRight size={14} /></a
      >{/if}
  </section>
{/snippet}

<style>
  .capture-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 1rem;
  }
  .capture-card {
    display: flex;
    min-height: 8.4rem;
    align-items: center;
    gap: 0.9rem;
    padding: 1.15rem;
    transition:
      transform 150ms ease,
      border-color 150ms ease,
      box-shadow 150ms ease;
  }
  .capture-card:hover {
    border-color: color-mix(in srgb, var(--accent) 34%, var(--line));
    box-shadow: var(--shadow-md);
    transform: translateY(-2px);
  }
  .capture-icon {
    display: grid;
    flex: 0 0 3.1rem;
    width: 3.1rem;
    height: 3.1rem;
    place-items: center;
    border-radius: 0.9rem;
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .capture-copy {
    display: grid;
    min-width: 0;
    gap: 0.22rem;
  }
  .capture-copy strong {
    font-size: 0.96rem;
  }
  .capture-copy small {
    color: var(--muted);
    line-height: 1.4;
  }
  :global(.capture-arrow) {
    flex: 0 0 auto;
    margin-left: auto;
    color: var(--faint);
  }
  .home-lower {
    margin-top: 1rem;
  }
  .dashboard-loading {
    display: flex;
    min-height: 15rem;
    align-items: center;
    justify-content: center;
    gap: 0.6rem;
    margin-top: 1rem;
    color: var(--muted);
  }
  .ready-card {
    display: flex;
    min-height: 15rem;
    align-items: center;
    gap: 1.3rem;
    padding: 1.35rem;
  }
  .ready-card p {
    max-width: 33rem;
  }
  .ready-illustration {
    display: grid;
    flex: 0 0 5rem;
    width: 5rem;
    height: 5rem;
    place-items: center;
    border: 1px dashed color-mix(in srgb, var(--accent) 38%, var(--line));
    border-radius: 1.3rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .dashboard-grid {
    display: grid;
    grid-template-columns: minmax(0, 1.45fr) minmax(19rem, 0.55fr);
    gap: 1rem;
  }
  .dashboard-aside {
    display: grid;
    align-content: start;
    gap: 1rem;
  }
  .recent-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .recent-item {
    display: flex;
    min-width: 0;
    align-items: center;
    gap: 0.65rem;
    padding: 0.75rem 1rem;
    border-bottom: 1px solid var(--line);
  }
  .recent-item:nth-child(odd) {
    border-right: 1px solid var(--line);
  }
  .recent-item:hover {
    background: var(--raised);
  }
  .recent-media {
    display: grid;
    flex: 0 0 3.2rem;
    width: 3.2rem;
    height: 3.2rem;
    place-items: center;
    overflow: hidden;
    border-radius: 0.65rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .recent-media img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .recent-item > span:last-child {
    display: grid;
    min-width: 0;
  }
  .recent-item strong,
  .recent-item small {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .recent-item small {
    color: var(--muted);
    font-size: 0.7rem;
  }
  .queue-summary {
    display: flex;
    min-height: 7.7rem;
    align-items: center;
    gap: 1rem;
    padding: 1.2rem;
  }
  .queue-summary p {
    margin: 0.15rem 0 0;
  }
  .queue-summary.compact {
    min-height: 0;
    padding: 0.9rem 1.2rem;
  }
  .queue-summary + .queue-summary {
    border-top: 1px solid var(--line);
  }
  .queue-number {
    display: grid;
    flex: 0 0 3rem;
    width: 3rem;
    height: 3rem;
    place-items: center;
    border-radius: 50%;
    background: var(--positive-wash);
    color: var(--positive);
    font-size: 1.15rem;
    font-weight: 780;
  }
  .queue-number.warning {
    background: var(--warning-wash);
    color: var(--warning);
  }
  .queue-link {
    display: flex;
    align-items: center;
    gap: 0.4rem;
    padding: 0.65rem 1rem;
    border-top: 1px solid var(--line);
    color: var(--muted);
    font-size: 0.72rem;
    font-weight: 650;
  }
  .queue-link :global(svg:last-child) {
    margin-left: auto;
  }
  .attention-card {
    padding: 0.3rem 0;
  }
  .attention-row {
    display: flex;
    align-items: center;
    gap: 0.65rem;
    padding: 0.75rem 1rem;
  }
  .attention-row + .attention-row {
    border-top: 1px solid var(--line);
  }
  .attention-icon {
    display: grid;
    flex: 0 0 2.5rem;
    width: 2.5rem;
    height: 2.5rem;
    place-items: center;
    border-radius: 0.7rem;
    background: var(--positive-wash);
    color: var(--positive);
  }
  .attention-icon.warning {
    background: var(--accent-wash);
    color: var(--accent);
  }
  .attention-icon.danger {
    background: var(--danger-wash);
    color: var(--danger);
  }
  .attention-row > div {
    display: grid;
    min-width: 0;
    flex: 1;
  }
  .attention-row strong {
    font-size: 0.78rem;
  }
  .attention-row small {
    color: var(--muted);
    font-size: 0.68rem;
  }
  @media (max-width: 1100px) {
    .capture-grid {
      grid-template-columns: 1fr;
    }
    .capture-card {
      min-height: 6.5rem;
    }
    .dashboard-grid {
      grid-template-columns: 1fr;
    }
  }
  @media (max-width: 680px) {
    .ready-card {
      align-items: flex-start;
    }
    .ready-illustration {
      display: none;
    }
    .recent-grid {
      grid-template-columns: 1fr;
    }
    .recent-item:nth-child(odd) {
      border-right: 0;
    }
  }
</style>
