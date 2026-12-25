<script lang="ts">
  import { onDestroy, onMount, untrack } from "svelte";
  import { api, ApiError, mediaUrl } from "$lib/api/client";
  import type {
    DocumentPage,
    DocumentRevision,
    NodeDetail,
  } from "$lib/api/types";
  import { documentFrame } from "$lib/documentHtml";
  import { confirmDiscard } from "$lib/confirm.svelte";
  import { guardUnsavedChanges } from "$lib/unsavedChanges";
  import { locale, t, tc } from "$lib/i18n";

  const {
    node,
    onchanged,
    selectedRevision = "",
    ondirty,
  }: {
    node: NodeDetail;
    onchanged: () => Promise<void>;
    selectedRevision?: string;
    /** Whether unsaved corrections exist, which leaving would lose. */
    ondirty?: (dirty: boolean) => void;
  } = $props();
  // Selection belongs to this mounted record; refreshes preserve the reader's place.
  let selection = $state(untrack(() => selectedRevision));
  let editing = $state(false);
  let drafts: DocumentPage[] = $state([]);
  let metadataDrafts: Record<string, string> = $state({});
  const metadataFields = [
    ["document_type", t("Document type")],
    ["document_date", t("Document date")],
    ["issuer", t("Issuer or sender")],
    ["reference", t("Reference")],
    ["invoice_number", t("Invoice number")],
    ["due_date", t("Due date")],
    ["total", t("Total (decimal, for example 120.00)")],
    ["currency", t("Currency as printed")],
  ];
  const reviewStates: Record<string, string> = {
    proposed: t("proposed"),
    accepted: t("accepted"),
    edited: t("edited"),
    rejected: t("rejected"),
    superseded: t("superseded"),
  };
  const metadataLabels: Record<string, string> = {
    document_type: t("document type"),
    document_date: t("document date"),
    issuer: t("issuer"),
    reference: t("reference"),
    invoice_number: t("invoice number"),
    due_date: t("due date"),
    total: t("total"),
    currency: t("currency"),
  };
  function reviewStateLabel(state: string): string {
    return reviewStates[state] ?? state;
  }
  function shownDate(value: string): string {
    return new Date(value).toLocaleString(locale());
  }
  let busy = $state(false);
  let error = $state("");
  let saved = $state(false);
  let loadedRevisions: DocumentRevision[] = $state([]);
  let disposed = false;
  let pending: { id: string; path: string; body: unknown } | null =
    $state(null);
  const revisions = $derived.by(() => {
    const values = [
      ...(node.document?.revisions ?? []),
      ...(node.document?.pending_revisions ?? []),
      ...loadedRevisions,
      node.document?.current,
    ];
    return [
      ...new Map(
        values
          .filter((value): value is DocumentRevision => !!value)
          .map((value) => [value.id, value]),
      ).values(),
    ];
  });
  const revision = $derived(
    revisions.find((value) => value.id === selection) ??
      node.document?.current ??
      revisions[0],
  );
  const sources = $derived([
    ...new Map(
      (revision?.source_manifest ?? []).map((source) => [
        source.media_asset_id,
        source,
      ]),
    ).values(),
  ]);
  onDestroy(() => {
    disposed = true;
  });
  onMount(() => {
    if (selectedRevision) void selectRevision(selectedRevision);
  });

  async function selectRevision(id: string) {
    selection = id;
    saved = false;
    error = "";
    const summary = revisions.find((value) => value.id === id);
    if (summary?.pages.length || busy) return;
    const nodeId = node.id;
    busy = true;
    try {
      const body = await api<DocumentRevision>(
        `/nodes/${nodeId}/document-revisions/${id}`,
      );
      if (!disposed && node.id === nodeId && selection === id)
        loadedRevisions = [
          ...loadedRevisions.filter((value) => value.id !== id),
          body,
        ];
    } catch (cause) {
      if (!disposed && node.id === nodeId)
        error = cause instanceof Error ? cause.message : String(cause);
    } finally {
      if (!disposed && node.id === nodeId) busy = false;
    }
  }

  function edit() {
    if (!revision) return;
    drafts = revision.pages.map((page) => ({
      ...page,
      uncertainties: [...page.uncertainties],
    }));
    metadataDrafts = Object.fromEntries(
      metadataFields.map(([key]) => [key, revision.metadata[key]?.value ?? ""]),
    );
    editing = true;
    error = "";
    saved = false;
  }

  function pageSnapshot(pages: readonly DocumentPage[]): string {
    return JSON.stringify(
      pages.map(({ page_id, status, html, uncertainties }) => [
        page_id,
        status,
        html,
        uncertainties,
      ]),
    );
  }

  const unsaved = $derived(
    editing &&
      !!revision &&
      (pending !== null ||
        pageSnapshot(drafts) !== pageSnapshot(revision.pages) ||
        metadataFields.some(
          ([key]) =>
            (metadataDrafts[key] ?? "") !==
            (revision.metadata[key]?.value ?? ""),
        )),
  );
  $effect(() => {
    ondirty?.(unsaved);
  });
  // Unmounted (another tab chosen and confirmed), nothing is left unsaved here.
  onDestroy(() => ondirty?.(false));
  guardUnsavedChanges(
    () => unsaved,
    t("If you leave now, your document corrections will be lost."),
  );

  async function cancel(): Promise<void> {
    if (
      unsaved &&
      !(await confirmDiscard(
        t("If you leave now, your document corrections will be lost."),
      ))
    )
      return;
    editing = false;
  }

  function move(index: number, offset: number) {
    const next = [...drafts];
    [next[index], next[index + offset]] = [next[index + offset], next[index]];
    drafts = next;
  }

  async function send() {
    if (!pending || busy) return;
    const request = pending;
    const nodeId = node.id;
    busy = true;
    error = "";
    try {
      await api(request.path, {
        method: "POST",
        json: request.body,
        headers: { "Idempotency-Key": request.id },
      });
      if (disposed || node.id !== nodeId) return;
      pending = null;
      editing = false;
      saved = true;
      selection = "";
      await onchanged();
    } catch (cause) {
      if (!disposed && node.id === nodeId) {
        error = `${saved ? `${t("Saved; refresh failed.")} ` : ""}${cause instanceof Error ? cause.message : String(cause)}`;
        if (
          cause instanceof ApiError &&
          [403, 404, 409, 422].includes(cause.status)
        ) {
          pending = null;
          if (cause.status === 409 && !saved) {
            try {
              await onchanged();
              error = t(
                "The record changed. It has been refreshed; check the originals before saving your draft again.",
              );
            } catch {
              error += ` ${t("Refresh this record before saving again.")}`;
            }
          }
        }
      }
    } finally {
      if (!disposed && node.id === nodeId) busy = false;
    }
  }

  function save() {
    if (!revision || pending) return;
    const id = crypto.randomUUID();
    pending = {
      id,
      path: `/nodes/${node.id}/document-revisions`,
      body: {
        operation_id: id,
        expected_version: node.version,
        source_revision_id: revision.id,
        payload: {
          schema: "pandary.document.v1",
          pages: drafts.map(({ page_id, status, html, uncertainties }) => ({
            page_id,
            status,
            html,
            uncertainties,
          })),
          metadata: Object.fromEntries(
            Object.entries(metadataDrafts)
              .filter(([, value]) => value.trim())
              .map(([key, value]) => [
                key,
                {
                  value,
                  source_page_ids:
                    revision.metadata[key]?.source_page_ids ??
                    drafts.map((page) => page.page_id),
                },
              ]),
          ),
        },
      },
    };
    void send();
  }

  function decide(decision: "accept" | "reject") {
    if (!revision || pending) return;
    const id = crypto.randomUUID();
    saved = false;
    pending = {
      id,
      path: `/review/${revision.id}/decide`,
      body: { operation_id: id, subject_type: "document", decision },
    };
    void send();
  }
</script>

<section class="card document-panel" aria-label={t("Document pages")}>
  <header>
    <div>
      <h2>{t("Document")}</h2>
      <p class="muted">{t("Readable text alongside the original evidence.")}</p>
    </div>
    {#if revisions.length}
      <label class="field"
        ><span>{t("Revision")}</span><select
          class="select"
          value={revision?.id}
          disabled={busy || editing || !!pending}
          onchange={(event) => void selectRevision(event.currentTarget.value)}
        >
          {#each revisions as value (value.id)}<option value={value.id}
              >{value.is_current
                ? t("Current · {state} · {date}", {
                    state: reviewStateLabel(value.review_state),
                    date: shownDate(value.created_at),
                  })
                : t("{state} · {date}", {
                    state: reviewStateLabel(value.review_state),
                    date: shownDate(value.created_at),
                  })}</option
            >{/each}
        </select></label
      >
    {/if}
  </header>
  {#if error}<p class="error" role="alert">{error}</p>{/if}
  {#if saved}<p role="status">{t("Document revision saved.")}</p>{/if}
  {#if pending && !busy}<button class="button" onclick={() => void send()}
      >{t("Retry the same request")}</button
    >{/if}
  {#if revision}
    <div class="toolbar">
      <span class="status-pill">{reviewStateLabel(revision.review_state)}</span>
      <span
        >{t("{count, plural, one {# page} other {# pages}} · {completeness}", {
          count: revision.page_count,
          completeness:
            revision.completeness === "partial"
              ? tc("document", "partly read")
              : tc("document", "complete"),
        })}</span
      >
      {#if revision.review_state === "proposed" && !editing}<button
          class="button primary"
          disabled={busy || !!pending}
          onclick={() => decide("accept")}>{t("Accept document")}</button
        ><button
          class="button"
          disabled={busy || !!pending}
          onclick={() => decide("reject")}>{t("Reject extraction")}</button
        >{/if}
      {#if !editing && revision.pages.length && ["proposed", "accepted", "edited"].includes(revision.review_state)}<button
          class="button"
          disabled={busy || !!pending}
          onclick={edit}>{t("Correct text or page order")}</button
        >{/if}
      <a
        class="button"
        href={`/api/v1/nodes/${node.id}/document-revisions/${revision.id}/export?format=html`}
        rel="external"
        download>{t("HTML")}</a
      >
      <a
        class="button"
        href={`/api/v1/nodes/${node.id}/document-revisions/${revision.id}/export?format=markdown`}
        rel="external"
        download>{t("Markdown")}</a
      >
    </div>
    {#if revision.completeness === "partial"}<p class="warning">
        {t(
          "Some pages could not be read. Check the originals before relying on this text.",
        )}
      </p>{/if}
    {#if !revision.is_current}<p class="muted">
        {t(
          "This revision is not the current document. Accepting a proposal will select it and retain the previous revision.",
        )}
      </p>{/if}
    {#if Object.keys(revision.metadata).length}<dl class="metadata">
        {#each Object.entries(revision.metadata) as [key, fact] (key)}<div>
            <dt>{metadataLabels[key] ?? key.replaceAll("_", " ")}</dt>
            <dd>
              {typeof fact.value === "string"
                ? fact.value
                : JSON.stringify(fact.value)}
            </dd>
          </div>{/each}
      </dl>{/if}
    <div class="originals">
      {#each sources as source, index (source.media_asset_id)}<a
          href={mediaUrl(source.media_asset_id, "original")}
          rel="external"
          target="_blank">{t("Original {index}", { index: index + 1 })}</a
        >{/each}
    </div>
    {#if editing}
      <p>
        {t(
          "Changes create a new revision. Keep unclear words marked as uncertain.",
        )}
      </p>
      <fieldset class="metadata-editor">
        <legend>{t("Document details")}</legend>
        {#each metadataFields as [key, label] (key)}
          <label class="field"
            ><span>{label}</span><input
              class="input"
              bind:value={metadataDrafts[key]}
              maxlength="2000"
              disabled={!!pending}
            /></label
          >
        {/each}
      </fieldset>
      {#each drafts as draft, index (draft.page_id)}<article class="page">
          <div class="toolbar">
            <h3>{t("Page {index}", { index: index + 1 })}</h3>
            <button
              class="button small"
              disabled={index === 0 || !!pending}
              onclick={() => move(index, -1)}
              aria-label={t("Move page {index} up", { index: index + 1 })}
              >{t("Up")}</button
            ><button
              class="button small"
              disabled={index === drafts.length - 1 || !!pending}
              onclick={() => move(index, 1)}
              aria-label={t("Move page {index} down", { index: index + 1 })}
              >{t("Down")}</button
            >
          </div>
          <label class="field"
            ><span>{t("Page outcome")}</span><select
              class="select"
              bind:value={draft.status}
              disabled={!!pending}
              ><option value="readable">{t("Readable")}</option><option
                value="blank">{t("Blank")}</option
              ><option value="unreadable">{t("Unreadable")}</option></select
            ></label
          >
          <label class="field"
            ><span>{t("HTML for page {index}", { index: index + 1 })}</span
            ><textarea
              class="input"
              rows="12"
              bind:value={draft.html}
              disabled={!!pending}></textarea></label
          >
        </article>{/each}
      <div class="toolbar">
        <button
          class="button primary"
          disabled={busy || !!pending}
          onclick={save}>{t("Save corrected revision")}</button
        ><button
          class="button"
          disabled={busy || !!pending}
          onclick={() => void cancel()}>{t("Cancel")}</button
        >
      </div>
    {:else}
      {#key revision.id}
        {#each revision.pages as page, index (page.page_id)}<article
            class="page"
          >
            <h3>
              {page.status === "readable"
                ? t("Page {index}", { index: index + 1 })
                : page.status === "blank"
                  ? t("Page {index} · blank", { index: index + 1 })
                  : page.status === "unreadable"
                    ? t("Page {index} · unreadable", { index: index + 1 })
                    : t("Page {index} · {status}", {
                        index: index + 1,
                        status: page.status,
                      })}
            </h3>
            {#if page.html}<iframe
                title={t("Document page {index}", { index: index + 1 })}
                sandbox=""
                referrerpolicy="no-referrer"
                srcdoc={documentFrame(page.html)}
              ></iframe>{:else}<p class="muted">
                {page.status === "blank"
                  ? t("Blank page.")
                  : t("No readable text was extracted.")}
              </p>{/if}
            {#if page.uncertainties.length}<ul class="warning">
                {#each page.uncertainties as uncertainty, uncertaintyIndex (uncertaintyIndex)}<li
                  >
                    {uncertainty}
                  </li>{/each}
              </ul>{/if}
          </article>{/each}
      {/key}
    {/if}
  {:else}<p class="muted">
      {t(
        "No document text yet. Add photos or a PDF in Evidence, then process this record with a document-enabled profile.",
      )}
    </p>{/if}
</section>

<style>
  .document-panel {
    padding: 1.25rem;
    display: grid;
    gap: 1rem;
  }
  header,
  .toolbar {
    display: flex;
    gap: 0.65rem;
    flex-wrap: wrap;
    align-items: center;
  }
  header {
    justify-content: space-between;
  }
  header h2,
  .page h3 {
    margin: 0;
  }
  .page {
    border-top: 1px solid var(--line);
    padding-top: 1rem;
    display: grid;
    gap: 0.75rem;
  }
  iframe {
    width: 100%;
    height: 32rem;
    border: 1px solid var(--line);
    border-radius: 0.5rem;
    background: white;
  }
  textarea {
    width: 100%;
    font-family: monospace;
  }
  .metadata {
    display: flex;
    flex-wrap: wrap;
    gap: 1rem 2rem;
    margin: 0;
  }
  dt {
    color: var(--muted);
    font-size: 0.8rem;
    text-transform: capitalize;
  }
  dd {
    margin: 0;
  }
  .originals {
    display: flex;
    flex-wrap: wrap;
    gap: 1rem;
  }
  .warning {
    color: var(--warning, #9a6200);
  }
  .error {
    color: var(--danger, #a52626);
  }
  @media (max-width: 600px) {
    .document-panel {
      padding: 0.8rem;
    }
    iframe {
      height: 26rem;
    }
  }
</style>
