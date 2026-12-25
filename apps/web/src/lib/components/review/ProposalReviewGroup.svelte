<script lang="ts">
  import { resolve } from "$app/paths";
  import Check from "@lucide/svelte/icons/check";
  import CheckCircle2 from "@lucide/svelte/icons/check-circle-2";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import CircleHelp from "@lucide/svelte/icons/circle-help";
  import Edit3 from "@lucide/svelte/icons/edit-3";
  import GitFork from "@lucide/svelte/icons/git-fork";
  import Square from "@lucide/svelte/icons/square";
  import ThumbsDown from "@lucide/svelte/icons/thumbs-down";
  import { mediaUrl } from "$lib/api/client";
  import type {
    NodeDetail,
    NodeKind,
    NodeLineageResult,
    ReviewProposal,
  } from "$lib/api/types";
  import type {
    ReviewGroup,
    ProposalFamily,
    ActiveReviewSplit,
  } from "$lib/review/presentation";
  import type { EvidenceLightboxImage } from "$lib/evidenceLightbox";
  import type { SplitSubmissionMetadata } from "$lib/splitSuccess";
  import SplitEditor from "$lib/components/SplitEditor.svelte";
  import { formatProposalValue } from "$lib/proposalValue";
  import { isMoneyDefinition } from "$lib/money";
  import MoneyValueInput from "$lib/components/catalogue/MoneyValueInput.svelte";
  import { locale, t } from "$lib/i18n";
  import { kindName, propertyName } from "$lib/i18n/builtInNames";

  const FIELD_LABELS: Record<string, string> = {
    title: t("Title"),
    description: t("Description"),
    search_description: t("Search description"),
  };

  const PROPOSAL_SOURCES: Record<string, string> = {
    model: t("model"),
    user: t("user"),
    system: t("system"),
    import: t("import"),
    imported: t("imported"),
    rule: t("rule"),
  };

  function fieldLabel(key: string): string {
    const builtIn = FIELD_LABELS[key];
    if (builtIn) return builtIn;
    const text = key.replaceAll("_", " ");
    return propertyName(text.charAt(0).toLocaleUpperCase() + text.slice(1));
  }

  function sourceLabel(kind: string): string {
    return PROPOSAL_SOURCES[kind] ?? kind.replaceAll("_", " ");
  }

  interface Props {
    group: ReviewGroup;
    evidence: ReviewProposal["evidence_media"];
    evidenceNotes: string[];
    expandedEvidence: boolean;
    selected: ReadonlySet<string>;
    busy: boolean;
    reviewSplitBusy: boolean;
    reviewSplitSubmitting: boolean;
    activeReviewSplit: ActiveReviewSplit | null;
    reviewSplitKinds: NodeKind[];
    editingId: string;
    editDraft: string;
    compatible: (proposals: ReviewProposal[]) => ReviewProposal[];
    openReviewSplit: (
      group: ReviewGroup,
      proposal?: ReviewProposal | null,
    ) => Promise<void>;
    submit: (
      items: ReviewProposal[],
      decision: "accept" | "reject",
    ) => Promise<void>;
    closeReviewSplit: () => void;
    handleReviewSplitSuccess: (
      result: NodeLineageResult,
      submission: SplitSubmissionMetadata,
    ) => Promise<void>;
    handleReviewSplitConflict: (refreshed: NodeDetail) => Promise<void>;
    handleReviewSplitBusyChange: (busy: boolean) => void;
    openReviewLightbox: (
      event: MouseEvent,
      images: EvidenceLightboxImage[],
      activeId: string,
    ) => void;
    previewEvidenceNote: (note: string) => string;
    toggleEvidenceExpanded: (nodeId: string) => void;
    proposalFamilies: (group: ReviewGroup) => ProposalFamily[];
    beginSelectionPointer: (id: string, event: PointerEvent) => void;
    chooseSelection: (id: string, event: MouseEvent) => void;
    decompositionItems: (proposal: ReviewProposal) => Record<string, unknown>[];
    itemQuantity: (item: Record<string, unknown>) => number;
    itemTitle: (item: Record<string, unknown>, position: number) => string;
    enumOptions: (proposal: ReviewProposal) => string[];
    saveEdit: (proposal: ReviewProposal) => Promise<void>;
    display: (value: unknown) => string;
    proposalEvidenceSummary: (proposal: ReviewProposal) => string;
    editable: (proposal: ReviewProposal) => boolean;
    beginEdit: (proposal: ReviewProposal) => void;
  }

  // Svelte permits one $props declaration; native bindings require a writable destructuring declaration.
  let {
    group,
    evidence,
    evidenceNotes,
    expandedEvidence,
    selected,
    busy,
    reviewSplitBusy,
    reviewSplitSubmitting,
    activeReviewSplit,
    reviewSplitKinds,
    editingId = $bindable(),
    editDraft = $bindable(),
    compatible,
    openReviewSplit,
    submit,
    closeReviewSplit,
    handleReviewSplitSuccess,
    handleReviewSplitConflict,
    handleReviewSplitBusyChange,
    openReviewLightbox,
    previewEvidenceNote,
    toggleEvidenceExpanded,
    proposalFamilies,
    beginSelectionPointer,
    chooseSelection,
    decompositionItems,
    itemQuantity,
    itemTitle,
    enumOptions,
    saveEdit,
    display,
    proposalEvidenceSummary,
    editable,
    beginEdit,
  }: Props = $props();

  function kindLabel(kind: string): string {
    const text = kind.replaceAll("_", " ");
    return kindName(text.charAt(0).toLocaleUpperCase() + text.slice(1));
  }
</script>

<article class="card record-group">
  <header class="record-heading">
    <a
      class="record-identity"
      href={resolve("/catalogue/[id]", { id: group.nodeId })}
    >
      {#if group.representativeMediaId && !evidence.length}
        <!-- Only when no evidence photo follows; otherwise it repeats it. -->
        <span class="record-thumb"
          ><img
            src={mediaUrl(group.representativeMediaId, "thumbnail")}
            alt=""
          /></span
        >
      {/if}
      <span class="record-name"
        ><small>{kindLabel(group.kind)}</small><strong>{group.title}</strong
        ></span
      >
      <ChevronRight size={16} />
    </a>
    <div class="record-actions">
      <span
        >{t("{count, plural, one {# suggestion} other {# suggestions}}", {
          count: group.proposals.length,
        })}</span
      >
      <button
        class="button small"
        type="button"
        disabled={busy || reviewSplitBusy}
        onclick={() => void openReviewSplit(group)}
        ><GitFork size={15} /> {t("Split into items")}</button
      >
      {#if compatible(group.proposals).length}<button
          class="button small"
          type="button"
          disabled={busy || reviewSplitSubmitting}
          onclick={() => submit(compatible(group.proposals), "accept")}
          ><CheckCircle2 size={15} /> {t("Accept compatible")}</button
        >{/if}
    </div>
  </header>

  {#if activeReviewSplit?.source.id === group.nodeId}
    {#key `${activeReviewSplit.source.id}:${activeReviewSplit.proposal?.id ?? "manual"}`}
      <SplitEditor
        source={activeReviewSplit.source}
        activeKinds={reviewSplitKinds}
        initialParts={activeReviewSplit.initialParts}
        proposalId={activeReviewSplit.proposal?.id ?? null}
        note={activeReviewSplit.proposal
          ? "Confirmed from the review workbench"
          : "Manual split from the review workbench"}
        oncancel={closeReviewSplit}
        onsuccess={handleReviewSplitSuccess}
        onversionconflict={handleReviewSplitConflict}
        onbusychange={handleReviewSplitBusyChange}
      />
    {/key}
  {/if}

  {#if evidence.length || evidenceNotes.length}
    <div
      class="record-evidence"
      aria-label={t("Evidence for {title}", { title: group.title })}
    >
      <div class="record-evidence-summary">
        <span class="record-evidence-count"
          >{t(
            "{photoCount, plural, one {# loaded photo} other {# loaded photos}} · {noteCount, plural, one {# note} other {# notes}}",
            { photoCount: evidence.length, noteCount: evidenceNotes.length },
          )}</span
        ><a href={resolve("/catalogue/[id]", { id: group.nodeId })}
          >{t("Open full record & evidence")}</a
        >
      </div>
      {#if evidence.length}<div class="evidence-strip">
          {#each expandedEvidence ? evidence : evidence.slice(0, 3) as media, position (media.id)}<a
              href={mediaUrl(media.id, "original")}
              rel="external"
              aria-label={t("Enlarge evidence photo {position} of {count}", {
                position: position + 1,
                count: evidence.length,
              })}
              onclick={(event) =>
                openReviewLightbox(
                  event,
                  evidence.map((image, imagePosition) => ({
                    id: image.id,
                    url: mediaUrl(image.id, "preview"),
                    thumbUrl: mediaUrl(image.id, "thumbnail"),
                    alt: t("Loaded evidence {imagePosition}", {
                      imagePosition: imagePosition + 1,
                    }),
                    label: t("Loaded evidence {imagePosition} of {count}", {
                      imagePosition: imagePosition + 1,
                      count: evidence.length,
                    }),
                  })),
                  media.id,
                )}><img src={mediaUrl(media.id, "thumbnail")} alt="" /></a
            >{/each}
        </div>{/if}
      {#if evidenceNotes.length}<div
          class:expanded={expandedEvidence}
          class="record-evidence-notes"
        >
          {#each expandedEvidence ? evidenceNotes : evidenceNotes.slice(0, 2) as note (note)}<p
            >
              {expandedEvidence ? note : previewEvidenceNote(note)}
            </p>{/each}
        </div>{/if}
      {#if evidence.length > 3 || evidenceNotes.length > 2}<button
          class="button small ghost evidence-toggle"
          type="button"
          aria-expanded={expandedEvidence}
          onclick={() => toggleEvidenceExpanded(group.nodeId)}
          >{expandedEvidence
            ? t("Show compact evidence")
            : t("Show all loaded evidence")}</button
        >{/if}
    </div>
  {/if}

  <div class="proposal-list">
    {#each proposalFamilies(group) as family (family.key)}
      <section
        class:tag-family={family.key === "tags"}
        class="proposal-family"
        role="group"
        aria-label={t("{title} suggestions", { title: family.title })}
      >
        <header class="proposal-family-heading">
          <h3>{family.title}</h3>
          <span
            >{t("{count, plural, one {# suggestion} other {# suggestions}}", {
              count: family.proposals.length,
            })}</span
          >
        </header>
        <div class:tag-proposal-list={family.key === "tags"}>
          {#each family.proposals as proposal (proposal.id)}
            {@const formattedValue = formatProposalValue(proposal.value)}
            <section
              class:selected={selected.has(proposal.id)}
              class:decomposition={proposal.subject_type === "decomposition"}
              class:tag-proposal={proposal.subject_type === "tag"}
              class="proposal-row"
              data-proposal-id={proposal.id}
            >
              <button
                class="proposal-select"
                type="button"
                aria-label={selected.has(proposal.id)
                  ? t("Deselect {field}", { field: proposal.field_key })
                  : t("Select {field}", { field: proposal.field_key })}
                aria-pressed={selected.has(proposal.id)}
                disabled={reviewSplitSubmitting}
                onpointerdown={(event) =>
                  beginSelectionPointer(proposal.id, event)}
                onclick={(event) => chooseSelection(proposal.id, event)}
              >
                {#if selected.has(proposal.id)}<CheckCircle2
                    size={18}
                  />{:else}<Square size={18} />{/if}
              </button>
              <div class="proposal-value">
                <span>{fieldLabel(proposal.field_key)}</span>
                {#if proposal.subject_type === "document"}
                  <strong>{t("Document extraction · needs review")}</strong>
                  <a
                    href={resolve(
                      `/catalogue/${group.nodeId}?document_revision=${encodeURIComponent(proposal.id)}`,
                    )}>{t("Read pages, compare originals, or correct text")}</a
                  >
                {:else if proposal.subject_type === "decomposition"}
                  <strong
                    >{t(
                      "The model found {count, plural, one {# distinct item group} other {# distinct item groups}}",
                      {
                        count: decompositionItems(proposal).length,
                      },
                    )}</strong
                  >
                  <div class="decomposition-summary">
                    {#each decompositionItems(proposal) as item, position (item)}
                      <span
                        ><b>{itemQuantity(item)}×</b>
                        {itemTitle(item, position)}</span
                      >
                    {/each}
                  </div>
                  <small
                    >{t(
                      "Review the groups and quantities before any records are created.",
                    )}</small
                  >
                {:else if editingId === proposal.id}
                  {#if isMoneyDefinition(proposal.field_key, proposal.value_type, proposal.value_schema)}
                    <MoneyValueInput
                      label={proposal.field_key === "purchase_price"
                        ? t("Purchase price")
                        : t("Resale value")}
                      bind:value={editDraft}
                      allowEstimate={proposal.field_key === "resale_value"}
                      offerDate={proposal.field_key !== "purchase_price"}
                      disabled={busy || reviewSplitSubmitting}
                    />
                  {:else if proposal.value_type === "boolean"}
                    <select
                      class="select edit-control"
                      aria-label={t("Edit {fieldKey} value", {
                        fieldKey: proposal.field_key,
                      })}
                      bind:value={editDraft}
                      disabled={reviewSplitSubmitting}
                      ><option value="true">{t("True")}</option><option
                        value="false">{t("False")}</option
                      ></select
                    >
                  {:else if proposal.value_type === "enum" && enumOptions(proposal).length}
                    <select
                      class="select edit-control"
                      aria-label={t("Edit {fieldKey} value", {
                        fieldKey: proposal.field_key,
                      })}
                      bind:value={editDraft}
                      disabled={reviewSplitSubmitting}
                      >{#each enumOptions(proposal) as option (option)}<option
                          value={option}>{option}</option
                        >{/each}</select
                    >
                  {:else if proposal.value_type === "number"}
                    <input
                      class="input edit-control"
                      type="text"
                      aria-label={t("Edit {fieldKey} value", {
                        fieldKey: proposal.field_key,
                      })}
                      inputmode={proposal.value_schema.integer === true
                        ? "numeric"
                        : "decimal"}
                      bind:value={editDraft}
                      disabled={reviewSplitSubmitting}
                    />
                  {:else if proposal.value_type === "date"}
                    <input
                      class="input edit-control"
                      type="date"
                      aria-label={t("Edit {fieldKey} value", {
                        fieldKey: proposal.field_key,
                      })}
                      bind:value={editDraft}
                      disabled={reviewSplitSubmitting}
                    />
                  {:else}
                    <textarea
                      class="textarea edit-value"
                      aria-label={t("Edit {fieldKey} value", {
                        fieldKey: proposal.field_key,
                      })}
                      bind:value={editDraft}
                      rows={["json", "interval", "measurement"].includes(
                        proposal.value_type,
                      )
                        ? 6
                        : 3}
                      disabled={reviewSplitSubmitting}></textarea>
                  {/if}
                  <div class="edit-actions">
                    <button
                      class="button small ghost"
                      type="button"
                      disabled={reviewSplitSubmitting}
                      onclick={() => (editingId = "")}>{t("Cancel")}</button
                    >
                    <button
                      class="button small primary"
                      type="button"
                      disabled={busy || reviewSplitSubmitting}
                      onclick={() => saveEdit(proposal)}
                      ><Check size={15} /> {t("Save & accept")}</button
                    >
                  </div>
                {:else}
                  {#if proposal.subject_type === "tag"}<strong class="tag-chip"
                      >{formattedValue.text}</strong
                    >{:else}<strong
                      >{formattedValue.text}{proposal.unit
                        ? ` ${proposal.unit}`
                        : ""}</strong
                    >{/if}
                  {#if formattedValue.details}<details
                      class="proposal-structured-details"
                    >
                      <summary>{t("Inspect structured value")}</summary>
                      <pre>{formattedValue.details}</pre>
                    </details>{/if}
                  {#if proposal.previous_value !== null && display(proposal.previous_value) !== display(proposal.value)}
                    <small class="previous"
                      >{t("Captured value: {previousValue}", {
                        previousValue: display(proposal.previous_value),
                      })}</small
                    >
                  {/if}
                  <small
                    class="proposal-source-evidence"
                    aria-label={t("Evidence for {fieldKey}: {evidence}", {
                      fieldKey: proposal.field_key,
                      evidence: proposalEvidenceSummary(proposal),
                    })}>{proposalEvidenceSummary(proposal)}</small
                  >
                  <small
                    >{t("Proposed by {sourceKind} · {createdAt}", {
                      sourceKind: sourceLabel(proposal.source_kind),
                      createdAt: new Date(proposal.created_at).toLocaleString(
                        locale(),
                      ),
                    })}</small
                  >
                {/if}
              </div>
              <div
                class="confidence"
                aria-describedby={proposal.confidence === null
                  ? `confidence-explanation-${proposal.id}`
                  : undefined}
              >
                {#if proposal.confidence === null}<CircleHelp
                    aria-hidden="true"
                    size={16}
                  /><span>{t("Confidence unavailable")}</span><span
                    id={`confidence-explanation-${proposal.id}`}
                    class="visually-hidden"
                    >{t(
                      "The source did not provide calibrated confidence.",
                    )}</span
                  >
                {:else}<span
                    class:low={proposal.confidence < 0.7}
                    class="confidence-value"
                    >{Math.round(proposal.confidence * 100)}%</span
                  ><span>{t("confidence")}</span>{/if}
              </div>
              <div class="proposal-actions">
                <button
                  class="icon-button reject"
                  type="button"
                  aria-label={t("Reject {fieldKey} suggestion", {
                    fieldKey: proposal.field_key,
                  })}
                  disabled={busy || reviewSplitSubmitting}
                  onclick={() => submit([proposal], "reject")}
                  ><ThumbsDown size={16} /></button
                >
                {#if proposal.subject_type === "decomposition"}
                  <button
                    class="button small primary"
                    type="button"
                    disabled={busy || reviewSplitBusy}
                    onclick={() => void openReviewSplit(group, proposal)}
                    ><GitFork size={15} /> {t("Review split")}</button
                  >
                {:else}
                  {#if editable(proposal)}<button
                      class="button small"
                      type="button"
                      aria-label={t("Edit {fieldKey} suggestion", {
                        fieldKey: proposal.field_key,
                      })}
                      disabled={busy || reviewSplitSubmitting}
                      onclick={() => beginEdit(proposal)}
                      ><Edit3 size={15} /> {t("Edit")}</button
                    >{/if}
                  <button
                    class="button small primary"
                    type="button"
                    aria-label={t("Accept {fieldKey} suggestion", {
                      fieldKey: proposal.field_key,
                    })}
                    disabled={busy || reviewSplitSubmitting}
                    onclick={() => submit([proposal], "accept")}
                    ><Check size={15} /> {t("Accept")}</button
                  >
                {/if}
              </div>
            </section>
          {/each}
        </div>
      </section>
    {/each}
  </div>
</article>

<style>
  .record-group {
    overflow: hidden;
  }
  .record-heading {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    padding: 0.75rem 0.9rem;
    border-bottom: 1px solid var(--line);
    background: var(--raised);
  }
  .record-identity {
    display: flex;
    min-width: 0;
    align-items: center;
    gap: 0.65rem;
  }
  .record-name {
    display: grid;
    min-width: 0;
  }
  .record-identity small {
    color: var(--muted);
    font-size: 0.62rem;
    text-transform: capitalize;
  }
  .record-identity strong {
    overflow: hidden;
    font-size: 0.84rem;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .record-thumb {
    display: grid;
    flex: 0 0 2.8rem;
    width: 2.8rem;
    height: 2.8rem;
    overflow: hidden;
    place-items: center;
    border-radius: 0.65rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .record-thumb img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .record-actions {
    display: flex;
    align-items: center;
    gap: 0.6rem;
    color: var(--muted);
    font-size: 0.68rem;
  }
  .record-evidence {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.65rem;
    padding: 0.7rem 0.9rem;
    border-bottom: 1px solid var(--line);
    background: color-mix(in srgb, var(--raised) 70%, var(--canvas));
  }
  .record-evidence-summary {
    display: flex;
    flex: 1 1 100%;
    align-items: center;
    justify-content: space-between;
    gap: 0.65rem;
    min-width: 0;
  }
  .record-evidence-count {
    color: var(--muted);
    font-size: 0.67rem;
    font-weight: 700;
  }
  .record-evidence-summary a {
    color: var(--accent-ink);
    font-size: 0.67rem;
    font-weight: 700;
    text-align: right;
  }
  .record-evidence .evidence-strip {
    flex: 0 1 12rem;
    width: min(100%, 12rem);
  }
  .record-evidence-notes {
    display: grid;
    flex: 1 1 14rem;
    gap: 0.2rem;
    min-width: 0;
  }
  .record-evidence-notes p {
    display: -webkit-box;
    overflow: hidden;
    margin: 0;
    color: var(--muted);
    font-size: 0.68rem;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
  }
  .record-evidence-notes.expanded p {
    display: block;
    overflow-wrap: anywhere;
    white-space: pre-wrap;
  }
  .evidence-toggle {
    margin-left: auto;
  }
  .proposal-list {
    display: grid;
  }
  .proposal-family {
    display: grid;
    border-bottom: 1px solid var(--line);
  }
  .proposal-family:last-child {
    border-bottom: 0;
  }
  .proposal-family-heading {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.65rem;
    padding: 0.55rem 0.9rem;
    background: color-mix(in srgb, var(--raised) 72%, var(--canvas));
    color: var(--muted);
  }
  .proposal-family-heading h3 {
    margin: 0;
    color: var(--ink);
    font-size: 0.72rem;
  }
  .proposal-family-heading span {
    font-size: 0.64rem;
  }
  .tag-proposal-list {
    display: grid;
    gap: 0.35rem;
    padding: 0.45rem 0.6rem;
    background: color-mix(in srgb, var(--accent-wash) 34%, transparent);
  }
  .proposal-row {
    display: grid;
    grid-template-columns: 2rem minmax(0, 1fr) 5.5rem auto;
    align-items: center;
    gap: 0.85rem;
    padding: 0.7rem 0.9rem;
    border-bottom: 1px solid var(--line);
  }
  .tag-proposal-list .proposal-row {
    padding: 0.55rem 0.3rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    background: var(--raised);
  }
  .proposal-row.decomposition {
    align-items: start;
    grid-template-columns: 2rem minmax(24rem, 1.35fr) 5.5rem auto;
  }
  .proposal-row:last-child {
    border-bottom: 0;
  }
  .proposal-row.selected {
    background: var(--accent-wash);
  }
  .proposal-select {
    display: grid;
    width: 2rem;
    height: 2rem;
    place-items: center;
    border: 0;
    background: transparent;
    color: var(--muted);
  }
  .proposal-row.selected .proposal-select {
    color: var(--accent);
  }
  /* Square tiles that keep a photo recognisable; the lightbox shows it whole. */
  .evidence-strip {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
  }
  .evidence-strip a {
    display: block;
    flex: 0 0 5.5rem;
    width: 5.5rem;
    height: 5.5rem;
    overflow: hidden;
    border: 1px solid var(--line);
    border-radius: 0.55rem;
    background: var(--raised);
    cursor: zoom-in;
  }
  .evidence-strip a:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  .evidence-strip img {
    display: block;
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .proposal-value {
    display: grid;
    min-width: 0;
    gap: 0.12rem;
  }
  .proposal-value > span {
    color: var(--muted);
    font-size: 0.67rem;
    font-weight: 680;
    text-transform: capitalize;
  }
  .proposal-value strong {
    overflow-wrap: anywhere;
    white-space: pre-wrap;
  }
  .proposal-structured-details {
    color: var(--muted);
    font-size: 0.64rem;
  }
  .proposal-structured-details summary {
    width: fit-content;
    cursor: pointer;
    color: var(--accent-ink);
    font-weight: 680;
  }
  .proposal-structured-details pre {
    max-width: 100%;
    margin: 0.35rem 0 0;
    overflow: auto;
    padding: 0.5rem;
    border: 1px solid var(--line);
    border-radius: 0.45rem;
    background: var(--canvas);
    color: var(--muted);
    font: inherit;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
  .tag-chip {
    width: fit-content;
    max-width: 100%;
    padding: 0.25rem 0.5rem;
    border: 1px solid color-mix(in srgb, var(--accent) 42%, var(--line));
    border-radius: 999px;
    background: var(--accent-wash);
    color: var(--accent-ink);
    font-size: 0.76rem;
    line-height: 1.25;
  }
  .proposal-value small {
    color: var(--muted);
    font-size: 0.62rem;
  }
  .proposal-source-evidence {
    width: fit-content;
    padding: 0.14rem 0.35rem;
    border: 1px solid var(--line);
    border-radius: 999px;
    background: var(--raised);
    color: var(--muted);
    font-weight: 680;
  }
  .proposal-value .previous {
    padding-left: 0.45rem;
    border-left: 2px solid var(--line);
  }
  .edit-value {
    min-height: 4.8rem;
    font-size: 0.78rem;
  }
  .edit-control {
    width: 100%;
    font-size: 0.78rem;
  }
  .edit-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.4rem;
  }
  .decomposition-summary {
    display: flex;
    flex-wrap: wrap;
    gap: 0.35rem;
    margin: 0.35rem 0;
  }
  .decomposition-summary span {
    padding: 0.28rem 0.45rem;
    border: 1px solid var(--line);
    border-radius: 0.45rem;
    background: var(--raised);
    font-size: 0.72rem;
  }
  .decomposition-summary b {
    color: var(--accent);
  }
  .confidence {
    display: grid;
    justify-items: center;
    color: var(--muted);
    font-size: 0.62rem;
    text-align: center;
  }
  .confidence-value {
    color: var(--positive);
    font-size: 1.05rem;
    font-weight: 740;
  }
  .confidence-value.low {
    color: var(--warning);
  }
  .proposal-actions {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 0.35rem;
  }
  .proposal-actions .button,
  .proposal-actions .icon-button {
    min-height: 2.75rem;
    height: 2.75rem;
    box-sizing: border-box;
  }
  .reject {
    color: var(--danger);
  }
  @media (max-width: 1120px) {
    .proposal-row {
      grid-template-columns: 2rem minmax(0, 1fr) auto;
    }
    .confidence {
      display: none;
    }
  }
  @media (max-width: 820px) {
    .record-heading {
      align-items: flex-start;
    }
    .record-actions {
      align-items: flex-end;
      flex-direction: column;
    }
    .proposal-row,
    .proposal-row.decomposition {
      grid-template-columns: 2rem minmax(0, 1fr);
    }
    .proposal-value {
      grid-column: 2;
    }
    .proposal-actions {
      grid-column: 2;
      justify-content: flex-start;
    }
  }
  @media (max-width: 560px) {
    .record-actions > span {
      display: none;
    }
    .proposal-row,
    .proposal-row.decomposition {
      grid-template-columns: 2rem 1fr;
    }
    .proposal-value {
      grid-column: 2;
    }
    .proposal-actions {
      display: grid;
      grid-column: 1 / -1;
      grid-template-columns: repeat(3, minmax(0, 1fr));
    }
    .proposal-actions .button {
      justify-content: center;
    }
    .record-evidence-summary {
      align-items: flex-start;
      flex-direction: column;
    }
    .record-evidence-summary a {
      text-align: left;
    }
    .record-evidence .evidence-strip {
      flex-basis: 100%;
      width: 100%;
    }
    .evidence-toggle {
      margin-left: 0;
    }
  }
</style>
