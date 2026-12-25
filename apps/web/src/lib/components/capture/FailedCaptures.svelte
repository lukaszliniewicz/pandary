<!--
  Captures the server refused, whole or in part. This browser holds the only copy of
  whatever was not sent, so discarding always asks first.
-->
<script lang="ts">
  import ImageIcon from "@lucide/svelte/icons/image";
  import RefreshCw from "@lucide/svelte/icons/refresh-cw";
  import Trash2 from "@lucide/svelte/icons/trash-2";
  import { resolve } from "$app/paths";
  import { confirmAction } from "$lib/confirm.svelte";
  import {
    captureQueueState,
    discardFailedCapture,
    retryCaptureQueue,
    type FailedCapture,
  } from "$lib/offline/captureQueue";
  import { notify } from "$lib/stores/toasts";
  import Rich from "$lib/components/Rich.svelte";
  import { locale, rich, t } from "$lib/i18n";

  let discardingId = $state("");

  const failures = $derived($captureQueueState.failures);

  function title(capture: FailedCapture): string {
    return (
      capture.provisionalName?.trim() ||
      capture.note?.trim().split("\n")[0] ||
      t("Unnamed capture")
    );
  }

  function files(count: number): string {
    return t("{count, plural, one {# file} other {# files}}", { count });
  }

  function savedAt(capture: FailedCapture): string {
    return new Date(capture.createdAt).toLocaleString(locale(), {
      dateStyle: "medium",
      timeStyle: "short",
    });
  }

  /** The queue hands out a new Blob on every read; the first one is enough. */
  function blobSource(image: HTMLImageElement, blob: Blob) {
    const url = URL.createObjectURL(blob);
    image.src = url;
    return { destroy: () => URL.revokeObjectURL(url) };
  }

  function discardWarning(capture: FailedCapture): string {
    if (capture.acceptedNodeId)
      return t(
        "What was already sent is not affected. Any files that were not sent exist only in this browser and will be deleted.",
      );
    if (!capture.fileCount)
      return t("It exists only in this browser and will be deleted.");
    return capture.fileCount === 1
      ? t("Its file exists only in this browser and will be deleted.")
      : t(
          "Its {count, plural, one {# file exists only in this browser and will be deleted.} other {# files exist only in this browser and will be deleted.}}",
          { count: capture.fileCount },
        );
  }

  async function discard(capture: FailedCapture): Promise<void> {
    const confirmed = await confirmAction({
      title: t("Discard “{capture}”?", { capture: title(capture) }),
      body: discardWarning(capture),
      confirm: t("Discard capture"),
      cancel: t("Keep it"),
      tone: "danger",
    });
    if (!confirmed) return;
    discardingId = capture.id;
    try {
      const outcome = await discardFailedCapture(capture.id);
      if (outcome === "kept")
        notify(
          t("That capture is waiting to be sent, so it was kept."),
          "neutral",
        );
      if (outcome === "gone")
        notify(
          t("That capture was already sent or discarded in another tab."),
          "neutral",
        );
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("The capture could not be discarded."),
        "danger",
      );
    } finally {
      discardingId = "";
    }
  }
</script>

{#if failures.length}
  <section class="card refused" aria-labelledby="refused-title">
    <header>
      <div>
        <h2 id="refused-title">
          {t(
            "{count, plural, one {# capture could not be sent} other {# captures could not be sent}}",
            { count: failures.length },
          )}
        </h2>
        <p>
          {t(
            "The server refused {count, plural, one {it} other {them}}, but nothing is lost: what was not sent is still saved in this browser. Try again once the cause is fixed, or discard what you don't need.",
            { count: failures.length },
          )}
        </p>
      </div>
      <button
        class="button"
        type="button"
        disabled={$captureQueueState.draining}
        onclick={() => void retryCaptureQueue()}
        ><RefreshCw size={16} /> {t("Try again")}</button
      >
    </header>
    <ul>
      {#each failures as capture (capture.id)}
        <li>
          {#if capture.firstImage}
            <img use:blobSource={capture.firstImage} alt="" />
          {:else}
            <span class="no-image"><ImageIcon size={20} /></span>
          {/if}
          <div class="details">
            <strong>{title(capture)}</strong>
            <span class="meta"
              >{files(capture.fileCount)} · {savedAt(capture)}</span
            >
            {#if capture.lastError}<span class="reason"
                >{capture.lastError}</span
              >{/if}
            {#if capture.acceptedNodeId}<span class="meta"
                ><Rich
                  parts={rich(
                    "Its record was created, but some files may be missing. <link>Open record</link>",
                  )}
                  >{#snippet link(text)}<a
                      href={resolve("/catalogue/[id]", {
                        id: capture.acceptedNodeId ?? "",
                      })}>{text}</a
                    >{/snippet}</Rich
                ></span
              >{/if}
          </div>
          <button
            class="button ghost small"
            type="button"
            aria-label={t("Discard {capture}", { capture: title(capture) })}
            disabled={discardingId === capture.id ||
              $captureQueueState.draining}
            onclick={() => void discard(capture)}
            ><Trash2 size={15} /> {t("Discard")}</button
          >
        </li>
      {/each}
    </ul>
  </section>
{/if}

<style>
  .refused {
    display: grid;
    gap: 0.9rem;
    margin-bottom: 1rem;
    padding: 1rem;
  }
  header {
    display: flex;
    flex-wrap: wrap;
    align-items: start;
    justify-content: space-between;
    gap: 0.75rem 1rem;
  }
  header > div {
    flex: 1 1 18rem;
  }
  h2 {
    margin: 0;
    font-size: 1.02rem;
  }
  p {
    max-width: 42rem;
    margin: 0.2rem 0 0;
    color: var(--muted);
    font-size: 0.86rem;
  }
  ul {
    display: grid;
    margin: 0;
    padding: 0;
    list-style: none;
  }
  li {
    display: flex;
    align-items: center;
    gap: 0.8rem;
    padding: 0.7rem 0;
    border-top: 1px solid var(--line);
  }
  li:last-child {
    padding-bottom: 0;
  }
  img,
  .no-image {
    width: 3.2rem;
    height: 3.2rem;
    flex: none;
    border-radius: 0.6rem;
  }
  img {
    object-fit: cover;
  }
  .no-image {
    display: grid;
    place-items: center;
    background: var(--paper);
    color: var(--muted);
  }
  .details {
    display: grid;
    min-width: 0;
    flex: 1;
    gap: 0.1rem;
  }
  .details strong {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .reason {
    color: var(--danger);
    font-size: 0.83rem;
    overflow-wrap: anywhere;
  }
</style>
