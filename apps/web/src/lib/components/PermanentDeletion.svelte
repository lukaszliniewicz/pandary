<!-- Shows what goes for good, and deletes exactly that. -->
<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import { onMount } from "svelte";
  import Dialog from "$lib/components/Dialog.svelte";
  import LoadError, { failureReason } from "$lib/components/LoadError.svelte";
  import {
    erase,
    previewErasure,
    previewOutdated,
    type ErasurePreview,
    type ErasureTarget,
  } from "$lib/erasure";
  import { fileSize } from "$lib/fileSize";
  import Rich from "$lib/components/Rich.svelte";
  import { listed, rich, t } from "$lib/i18n";

  interface Props {
    target: ErasureTarget;
    /** The record's name, when it is one record. */
    name?: string;
    ondeleted: (records: number) => void;
    onclose: () => void;
  }

  const { target, name, ondeleted, onclose }: Props = $props();

  let preview = $state<ErasurePreview | null>(null);
  let failure = $state("");
  let error = $state("");
  let busy = $state(false);

  function summary(found: ErasurePreview): string {
    const contents = listed(
      [
        found.photos
          ? t("{photos, plural, one {# photo} other {# photos}}", {
              photos: found.photos,
            })
          : "",
        found.notes
          ? t(
              "{notes, plural, one {# note or recording} other {# notes and recordings}}",
              { notes: found.notes },
            )
          : "",
        found.documents
          ? t("{documents, plural, one {# document} other {# documents}}", {
              documents: found.documents,
            })
          : "",
      ].filter(Boolean),
    );
    const bytes = found.bytes ? fileSize(found.bytes) : "";
    if (name) {
      if (contents && bytes)
        return t("This deletes it with {contents}, and frees {bytes}.", {
          contents,
          bytes,
        });
      if (contents) return t("This deletes it with {contents}.", { contents });
      if (bytes) return t("This deletes it, and frees {bytes}.", { bytes });
      return t("This deletes it.");
    }
    const records = found.records;
    if (contents && bytes)
      return t(
        "{records, plural, one {This deletes # record with {contents}, and frees {bytes}.} other {This deletes # records with {contents}, and frees {bytes}.}}",
        { records, contents, bytes },
      );
    if (contents)
      return t(
        "{records, plural, one {This deletes # record with {contents}.} other {This deletes # records with {contents}.}}",
        { records, contents },
      );
    if (bytes)
      return t(
        "{records, plural, one {This deletes # record, and frees {bytes}.} other {This deletes # records, and frees {bytes}.}}",
        { records, bytes },
      );
    return t(
      "{records, plural, one {This deletes # record.} other {This deletes # records.}}",
      { records },
    );
  }

  onMount(load);

  async function load(): Promise<void> {
    failure = "";
    try {
      preview = await previewErasure(target);
    } catch (reason) {
      failure = failureReason(reason);
    }
  }

  async function remove(): Promise<void> {
    if (!preview || busy) return;
    busy = true;
    error = "";
    try {
      await erase(target, preview.digest);
      ondeleted(preview.records);
    } catch (reason) {
      if (previewOutdated(reason)) {
        await load();
        error = t("Something changed in the meantime. Please check again.");
      } else
        error = t("Nothing was deleted. {reason}", {
          reason: failureReason(reason),
        });
    } finally {
      busy = false;
    }
  }
</script>

<Dialog labelledby="permanent-title" closeOnBackdrop={false} {busy} {onclose}>
  <div class="card permanent">
    <h2 id="permanent-title">
      {name ? t("Delete {name} permanently?", { name }) : t("Empty Trash?")}
    </h2>
    {#if failure}
      <LoadError
        message={t("Could not count what would go.")}
        reason={failure}
        onretry={load}
      />
    {:else if !preview}
      <p class="muted" role="status">
        <LoaderCircle class="spin" size={16} />
        {t("Counting what would go")}
      </p>
    {:else}
      {#if preview.records}<p>{summary(preview)}</p>{/if}
      {#if preview.blocked}
        <p>
          {t(
            "{count, plural, one {# record stays in Trash, because something you still use is inside it. Move that elsewhere first.} other {# records stay in Trash, because something you still use is inside them. Move that elsewhere first.}}",
            { count: preview.blocked },
          )}
        </p>
      {/if}
      {#if preview.kept_shared}
        <p>
          {t(
            "{count, plural, one {# photo or note stays, because another record uses it.} other {# photos and notes stay, because another record uses them.}}",
            { count: preview.kept_shared },
          )}
        </p>
      {/if}
      {#if preview.records}
        <p>
          <Rich
            parts={rich(
              "<strong>This cannot be undone.</strong> Older backups of the server still contain {records, plural, one {it} other {them}} until they are removed.",
              { records: preview.records },
            )}
          />
        </p>
      {/if}
    {/if}
    {#if error}<p class="form-error" role="alert">{error}</p>{/if}
    <footer>
      <button
        class="button ghost"
        type="button"
        disabled={busy}
        onclick={onclose}>{t("Cancel")}</button
      >
      <button
        class="button danger"
        type="button"
        disabled={busy || !preview?.records || Boolean(failure)}
        onclick={remove}
      >
        {#if busy}<LoaderCircle class="spin" size={16} />{/if}
        {name || !preview?.records
          ? t("Delete permanently")
          : t(
              "Delete {records, plural, one {# record} other {# records}} permanently",
              { records: preview.records },
            )}
      </button>
    </footer>
  </div>
</Dialog>

<style>
  .permanent {
    display: grid;
    width: min(100%, 31rem);
    max-height: calc(100dvh - 2.4rem);
    gap: 1rem;
    padding: 1.25rem;
    overflow: auto;
  }
  h2,
  p {
    margin: 0;
    overflow-wrap: anywhere;
  }
  p {
    line-height: 1.5;
  }
  footer {
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 0.6rem;
  }
</style>
