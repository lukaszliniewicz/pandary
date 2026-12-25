<script lang="ts">
  import { recordTitle } from "$lib/recordTitle";
  import { goto } from "$app/navigation";
  import { resolve } from "$app/paths";
  import ArrowLeft from "@lucide/svelte/icons/arrow-left";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import RefreshCw from "@lucide/svelte/icons/refresh-cw";
  import RotateCcw from "@lucide/svelte/icons/rotate-ccw";
  import Trash2 from "@lucide/svelte/icons/trash-2";
  import { onDestroy } from "svelte";
  import { api, ApiError } from "$lib/api/client";
  import { newUuid } from "$lib/browserCrypto";
  import LoadMore from "$lib/components/LoadMore.svelte";
  import PageHeader from "$lib/components/PageHeader.svelte";
  import PermanentDeletion from "$lib/components/PermanentDeletion.svelte";
  import TrashEmptying from "$lib/components/TrashEmptying.svelte";
  import { appendPage, nextPagePath } from "$lib/api/paging";
  import { authState } from "$lib/stores/auth";
  import { sessionIdentity } from "$lib/sessionScope";
  import { notify } from "$lib/stores/toasts";
  import {
    canRestore,
    isRestoredReceipt,
    restorePacketFor,
    type DeletedItem,
    type DeletedPage,
    type RestorePacket,
  } from "$lib/trash";
  import { locale, t } from "$lib/i18n";

  let items: DeletedItem[] = $state([]);
  let total = $state(0);
  let nextCursor: string | null = $state(null);
  let loadingMore = $state(false);
  let loading = $state(false);
  let busy = $state(false);
  let readError = $state("");
  let writeError = $state("");
  let notice = $state("");
  let pending: RestorePacket | null = $state(null);
  let confirmed: RestorePacket | null = $state(null);
  let needsReview = $state(false);
  let reviewed = $state(false);
  let uncertain = $state(false);
  let mayRetry = $state(false);
  let now = $state(Date.now());
  let identity = $state<string | null>(null);
  let generation = 0;
  let listRead = 0;
  let loadedIdentity: string | null = null;
  let disposed = false;
  let expiryTimer: ReturnType<typeof setTimeout> | undefined;
  let deleting = $state<DeletedItem | "all" | null>(null);
  let emptying = $state<TrashEmptying>();
  let erasing = $state(false);
  const authenticated = $derived($authState.status === "authenticated");
  const manage = $derived(
    $authState.status === "authenticated" &&
      $authState.session.role !== "member",
  );
  const blocked = $derived(
    !authenticated ||
      busy ||
      loading ||
      erasing ||
      Boolean(readError) ||
      needsReview ||
      Boolean(confirmed),
  );

  const unsubscribe = authState.subscribe((state) => {
    const next = sessionIdentity(state);
    if (next === identity) return;
    identity = next;
    generation += 1;
    listRead += 1;
    loadedIdentity = null;
    stopExpiry();
    items = [];
    pending = null;
    confirmed = null;
    deleting = null;
    erasing = false;
    busy = false;
    loading = false;
    readError = "";
    writeError = "";
    notice = "";
    needsReview = false;
    reviewed = false;
    uncertain = false;
    mayRetry = false;
    now = Date.now();
  });
  $effect(() => syncIdentity(identity, authenticated));
  function syncIdentity(id: string | null, allowed: boolean): void {
    if (!disposed && id && allowed && loadedIdentity !== id) {
      loadedIdentity = id;
      void load();
    }
  }
  onDestroy(() => {
    disposed = true;
    generation += 1;
    listRead += 1;
    stopExpiry();
    unsubscribe();
  });
  function current(
    expectedGeneration: number,
    expectedIdentity: string | null,
  ): boolean {
    return (
      !disposed &&
      authenticated &&
      generation === expectedGeneration &&
      identity === expectedIdentity
    );
  }
  function stopExpiry(): void {
    if (expiryTimer !== undefined) clearTimeout(expiryTimer);
    expiryTimer = undefined;
  }
  function scheduleExpiry(): void {
    stopExpiry();
    if (
      disposed ||
      !authenticated ||
      !items.some((item) => canRestore(item, Date.now()))
    )
      return;
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    expiryTimer = setTimeout(() => {
      if (!current(expectedGeneration, expectedIdentity)) return;
      now = Date.now();
      scheduleExpiry();
    }, 60_000);
  }
  async function load(): Promise<boolean> {
    if (disposed || !authenticated) return false;
    stopExpiry();
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    const request = ++listRead;
    const owns = () =>
      current(expectedGeneration, expectedIdentity) && request === listRead;
    loading = true;
    readError = "";
    reviewed = false;
    try {
      const page = await api<DeletedPage>("/nodes/deleted");
      if (!owns()) return false;
      items = page.items;
      total = page.total;
      nextCursor = page.next_cursor;
      now = Date.now();
      if (needsReview) reviewed = true;
      return true;
    } catch (error) {
      if (owns())
        readError =
          error instanceof Error ? error.message : t("Could not load Trash");
      return false;
    } finally {
      if (owns()) {
        loading = false;
        scheduleExpiry();
      }
    }
  }
  async function loadMore(): Promise<void> {
    if (!nextCursor || loadingMore || disposed || !authenticated) return;
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    const request = listRead;
    const owns = () =>
      current(expectedGeneration, expectedIdentity) && request === listRead;
    loadingMore = true;
    try {
      const page = await api<DeletedPage>(
        nextPagePath("/nodes/deleted", nextCursor),
      );
      if (!owns()) return;
      items = appendPage(items, page.items, (item) => item.node_id);
      total = page.total;
      nextCursor = page.next_cursor;
    } catch (error) {
      if (owns())
        notify(
          error instanceof Error
            ? error.message
            : t("Could not load more of Trash"),
          "danger",
        );
    } finally {
      if (owns()) loadingMore = false;
    }
  }
  function finishReview(): void {
    if (
      disposed ||
      !authenticated ||
      busy ||
      loading ||
      readError ||
      !needsReview ||
      !reviewed ||
      (uncertain && pending)
    )
      return;
    pending = null;
    needsReview = false;
    reviewed = false;
    uncertain = false;
    mayRetry = false;
    writeError = "";
    notice = "";
  }
  function stopRecovery(): void {
    if (disposed || !authenticated || busy || loading || !uncertain || !pending)
      return;
    pending = null;
    uncertain = false;
    mayRetry = false;
    writeError = "";
    notice = t(
      "Local recovery stopped. This did not undo or confirm the earlier restore. Refresh and review Trash before another restore.",
    );
  }
  async function navigateRestored(
    packet: RestorePacket,
    expectedGeneration: number,
    expectedIdentity: string | null,
  ): Promise<void> {
    if (!current(expectedGeneration, expectedIdentity)) return;
    try {
      await goto(resolve("/catalogue/[id]", { id: packet.nodeId }));
      if (current(expectedGeneration, expectedIdentity)) {
        confirmed = null;
        notice = "";
      }
    } catch {
      if (current(expectedGeneration, expectedIdentity))
        notice = t(
          "The item was restored, but its page could not be opened. Open restored item or refresh Trash.",
        );
    }
  }
  async function reconcileConfirmed(
    packet: RestorePacket,
    expectedGeneration: number,
    expectedIdentity: string | null,
  ): Promise<void> {
    if (!current(expectedGeneration, expectedIdentity)) return;
    if (items.some((item) => item.node_id === packet.nodeId)) {
      confirmed = null;
      needsReview = true;
      reviewed = true;
      notice = t(
        "The earlier restore is confirmed, but this item is in Trash again. Review its current recovery period before starting a new restore.",
      );
    } else await navigateRestored(packet, expectedGeneration, expectedIdentity);
  }
  async function refreshTrash(): Promise<void> {
    if (disposed || !authenticated || busy || loading) return;
    const packet = confirmed;
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    if (packet) busy = true;
    try {
      const loaded = await load();
      if (packet && loaded && current(expectedGeneration, expectedIdentity))
        await reconcileConfirmed(packet, expectedGeneration, expectedIdentity);
    } finally {
      if (packet && current(expectedGeneration, expectedIdentity)) busy = false;
    }
  }
  async function openRestored(): Promise<void> {
    if (
      disposed ||
      !authenticated ||
      busy ||
      loading ||
      readError ||
      !confirmed
    )
      return;
    const packet = confirmed;
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    busy = true;
    try {
      await navigateRestored(packet, expectedGeneration, expectedIdentity);
    } finally {
      if (current(expectedGeneration, expectedIdentity)) busy = false;
    }
  }
  async function sendRestore(packet: RestorePacket): Promise<void> {
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    const previouslyUncertain = uncertain;
    busy = true;
    writeError = "";
    notice = "";
    reviewed = false;
    try {
      const receipt = await api<unknown>(
        `/nodes/${packet.nodeId}/restore-deleted?expected_version=${packet.expectedVersion}`,
        {
          method: "POST",
          headers: { "Idempotency-Key": packet.operationId },
        },
      );
      if (!current(expectedGeneration, expectedIdentity)) return;
      if (!isRestoredReceipt(receipt, packet))
        throw new Error(
          t("The restore response did not contain a matching receipt."),
        );
      pending = null;
      uncertain = false;
      mayRetry = false;
      needsReview = false;
      confirmed = packet;
      notify(t("Item restored."), "positive");
      if (await load()) {
        if (current(expectedGeneration, expectedIdentity))
          await reconcileConfirmed(
            packet,
            expectedGeneration,
            expectedIdentity,
          );
      } else if (current(expectedGeneration, expectedIdentity))
        notice = t(
          "The item was restored, but Trash could not be refreshed. Refresh Trash to load current results.",
        );
    } catch (error) {
      if (!current(expectedGeneration, expectedIdentity)) return;
      const definite =
        error instanceof ApiError &&
        error.status >= 400 &&
        error.status < 500 &&
        error.status !== 408;
      if (definite) {
        writeError = error.message;
        mayRetry = false;
        if (error.status === 409 || previouslyUncertain) {
          needsReview = true;
          uncertain = previouslyUncertain;
        } else {
          pending = null;
          needsReview = false;
          uncertain = false;
        }
      } else {
        writeError = t(
          "Could not confirm the restore. It may already have completed. Retry the same restore request or refresh Trash and review the result.",
        );
        uncertain = true;
        mayRetry = true;
        needsReview = true;
      }
    } finally {
      if (current(expectedGeneration, expectedIdentity)) busy = false;
    }
  }
  async function restore(item: DeletedItem): Promise<void> {
    if (
      disposed ||
      blocked ||
      !items.some(
        (row) => row.node_id === item.node_id && row.version === item.version,
      )
    )
      return;
    if (!canRestore(item, Date.now())) {
      now = Date.now();
      writeError = t(
        "This item's recovery period has ended. Refresh Trash for its current state.",
      );
      return;
    }
    const packet = restorePacketFor(item, newUuid());
    pending = packet;
    await sendRestore(packet);
  }
  function deleted(records: number): void {
    const all = deleting === "all";
    deleting = null;
    if (all) void emptying?.follow();
    else {
      notify(
        records === 1
          ? t("Deleted permanently.")
          : t("Records deleted permanently."),
        "positive",
      );
      void load();
    }
  }
  async function retryRestore(): Promise<void> {
    if (
      disposed ||
      !authenticated ||
      busy ||
      loading ||
      !pending ||
      !uncertain ||
      !mayRetry
    )
      return;
    await sendRestore(pending);
  }
</script>

<nav class="breadcrumb" aria-label={t("Breadcrumb")}>
  <a href={resolve("/catalogue")}><ArrowLeft size={15} /> {t("Find")}</a>
</nav>
<PageHeader
  title={t("Trash")}
  description={t("Restore an item while its recovery period is open.")}
>
  <button
    class="button"
    type="button"
    disabled={!authenticated || busy || loading}
    onclick={refreshTrash}><RefreshCw size={17} /> {t("Refresh Trash")}</button
  >
  {#if manage && items.length}
    <button
      class="button danger"
      type="button"
      disabled={blocked}
      onclick={() => (deleting = "all")}
      ><Trash2 size={17} /> {t("Empty Trash")}</button
    >
  {/if}
</PageHeader>

{#if readError || writeError || notice || needsReview}
  <section class="card recovery-card" aria-label={t("Restore recovery")}>
    {#if writeError}<p role="alert">{writeError}</p>{/if}
    {#if readError}<p role="alert">{readError}</p>{/if}
    {#if notice}<p role="status">{notice}</p>{/if}
    {#if uncertain && pending}
      <p>
        {t(
          "A missing Trash row does not confirm the earlier restore of {displayName}. Retrying uses the original request.",
          { displayName: pending.displayName },
        )}
      </p>
      <div class="recovery-actions">
        <button
          class="button small"
          type="button"
          disabled={busy || loading || !mayRetry}
          onclick={retryRestore}>{t("Retry same restore")}</button
        >
        <button
          class="button small ghost"
          type="button"
          disabled={busy || loading}
          onclick={stopRecovery}>{t("Stop local recovery")}</button
        >
      </div>
    {/if}
    {#if needsReview}
      <p>
        {t(
          "Refresh and review current Trash items before starting another restore.",
        )}
      </p>
      <button
        class="button small"
        type="button"
        disabled={busy ||
          loading ||
          Boolean(readError) ||
          !reviewed ||
          Boolean(uncertain && pending)}
        onclick={finishReview}>{t("Finish restore review")}</button
      >
    {/if}
    {#if confirmed && !readError}
      <button
        class="button small"
        type="button"
        disabled={busy || loading}
        onclick={openRestored}>{t("Open restored item")}</button
      >
    {/if}
  </section>
{/if}

{#if authenticated}
  {#key identity}
    <TrashEmptying
      bind:this={emptying}
      bind:running={erasing}
      {manage}
      onfinished={refreshTrash}
    />
  {/key}
{/if}

{#if !authenticated}
  <section class="card empty">
    <Trash2 size={24} />
    <h2>{t("Sign in to view Trash")}</h2>
  </section>
{:else if loading && !items.length}
  <section class="card loading">
    <LoaderCircle size={20} class="spin" />
    {t("Loading Trash…")}
  </section>
{:else if !items.length}
  <section class="card empty">
    <Trash2 size={24} />
    <h2>{t("No deleted items")}</h2>
    <p>
      {t("Items you delete will appear here during their recovery period.")}
    </p>
  </section>
{:else}
  <div class="deleted-list">
    {#each items as item (item.node_id)}
      <article class="card deleted-item">
        <div>
          <h2>{recordTitle(item.display_name, "Item")}</h2>
          <p>
            {t("Deleted {deletedAt} · Restore by {purgeAfter}", {
              deletedAt: new Date(item.deleted_at).toLocaleString(locale()),
              purgeAfter: new Date(item.purge_after).toLocaleString(locale()),
            })}
          </p>
        </div>
        <div class="item-actions">
          {#if canRestore(item, now)}<button
              class="button small"
              type="button"
              disabled={blocked}
              onclick={() => restore(item)}
              >{#if busy && pending?.nodeId === item.node_id}<LoaderCircle
                  size={15}
                  class="spin"
                />{:else}<RotateCcw size={15} />{/if}
              {t("Restore")}</button
            >{:else}<span class="status-pill">{t("Recovery period ended")}</span
            >{/if}
          {#if manage}
            <button
              class="icon-button"
              type="button"
              aria-label={t("Delete {name} permanently", {
                name: recordTitle(item.display_name, "Item"),
              })}
              title={t("Delete permanently")}
              disabled={blocked}
              onclick={() => (deleting = item)}><Trash2 size={16} /></button
            >
          {/if}
        </div>
      </article>
    {/each}
  </div>
  <LoadMore
    shown={items.length}
    {total}
    hasMore={nextCursor !== null}
    loading={loadingMore}
    onmore={loadMore}
  />
{/if}

{#if deleting}
  <PermanentDeletion
    target={deleting === "all"
      ? { all: true }
      : { node_ids: [deleting.node_id] }}
    name={deleting === "all"
      ? undefined
      : recordTitle(deleting.display_name, "Item")}
    ondeleted={deleted}
    onclose={() => (deleting = null)}
  />
{/if}

<style>
  .item-actions {
    display: flex;
    flex: none;
    align-items: center;
    gap: 0.5rem;
  }
  .breadcrumb {
    margin-bottom: 1.2rem;
    color: var(--muted);
    font-size: 0.75rem;
  }
  .breadcrumb a {
    display: inline-flex;
    align-items: center;
    gap: 0.3rem;
  }
  .deleted-list {
    display: grid;
    gap: 0.8rem;
  }
  .deleted-item {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    padding: 1rem 1.2rem;
  }
  .deleted-item h2 {
    font-size: 1rem;
  }
  .deleted-item p {
    margin: 0.35rem 0 0;
    color: var(--muted);
    font-size: 0.75rem;
  }
  .loading {
    display: flex;
    align-items: center;
    gap: 0.6rem;
    padding: 1.4rem;
    color: var(--muted);
  }
  .empty {
    display: grid;
    justify-items: center;
    gap: 0.6rem;
    padding: 3rem 1rem;
    text-align: center;
    color: var(--muted);
  }
  .empty h2,
  .empty p {
    margin: 0;
  }
  .recovery-card {
    display: grid;
    gap: 0.75rem;
    padding: 1rem 1.2rem;
    margin-bottom: 1rem;
    overflow-wrap: anywhere;
  }
  .recovery-card p {
    margin: 0;
  }
  .recovery-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
  }
  @media (max-width: 680px) {
    .deleted-item {
      align-items: flex-start;
      flex-direction: column;
    }
  }
</style>
