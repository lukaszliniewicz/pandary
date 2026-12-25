<script lang="ts">
  import { resolve } from "$app/paths";
  import Check from "@lucide/svelte/icons/check";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import ThumbsDown from "@lucide/svelte/icons/thumbs-down";
  import type { NodeReclassificationView } from "$lib/api/types";
  import type { CorrectionDraft } from "$lib/review/presentation";
  import {
    correctionValue,
    type ReclassificationDiff,
  } from "$lib/reclassification";
  import { mediaUrl } from "$lib/api/client";
  import type { EvidenceLightboxImage } from "$lib/evidenceLightbox";
  import { locale, t } from "$lib/i18n";

  const CORRECTION_STATES: Record<string, string> = {
    generating: t("generating"),
    proposed: t("proposed"),
    accepted: t("accepted"),
    rejected: t("rejected"),
    stale: t("stale"),
    failed: t("failed"),
  };

  const DIFF_STATES: Record<string, string> = {
    added: t("added"),
    changed: t("changed"),
    unchanged: t("unchanged"),
    omitted: t("Not addressed · current value stays"),
  };

  interface Props {
    candidate: NodeReclassificationView;
    diff: ReclassificationDiff | undefined;
    draft: CorrectionDraft | undefined;
    correctionActionId: string;
    correctionErrors: Readonly<Record<string, string>>;
    correctionTitle: (candidate: NodeReclassificationView) => string;
    correctionKind: (candidate: NodeReclassificationView) => string;
    correctionMediaUrl: (
      candidate: NodeReclassificationView,
      media: NodeReclassificationView["evidence_media"][number],
    ) => string;
    correctionStateCopy: (candidate: NodeReclassificationView) => string;
    openReviewLightbox: (
      event: MouseEvent,
      images: EvidenceLightboxImage[],
      activeId: string,
    ) => void;
    decideCorrection: (
      candidate: NodeReclassificationView,
      decision: "accept" | "reject",
    ) => Promise<void>;
  }

  const {
    candidate,
    diff,
    draft = $bindable(),
    correctionActionId,
    correctionErrors,
    correctionTitle,
    correctionKind,
    correctionMediaUrl,
    correctionStateCopy,
    openReviewLightbox,
    decideCorrection,
  }: Props = $props();
</script>

<article class="card correction-card" data-correction-state={candidate.state}>
  <header class="correction-heading">
    <div>
      <p class="eyebrow">{correctionKind(candidate)}</p>
      <h2>{correctionTitle(candidate)}</h2>
      <p class="muted small-copy">
        {t("Requested {requestedAt}", {
          requestedAt: new Date(candidate.created_at).toLocaleString(locale()),
        })}
      </p>
    </div>
    <div class="correction-heading-actions">
      <span class="status-pill"
        >{CORRECTION_STATES[candidate.state] ?? candidate.state}</span
      ><a
        class="button small ghost"
        href={resolve("/catalogue/[id]", { id: candidate.node_id })}
        >{t("Open item")}</a
      >
    </div>
  </header>

  {#if candidate.evidence_media.length}
    <div
      class="correction-evidence"
      aria-label={t("Original correction evidence")}
    >
      {#each candidate.evidence_media
        .filter((media) => media.mime_type.startsWith("image/"))
        .slice(0, 3) as media (media.media_asset_id)}
        <a
          href={correctionMediaUrl(candidate, media)}
          rel="external"
          onclick={(event) =>
            openReviewLightbox(
              event,
              candidate.evidence_media
                .filter((image) => image.mime_type.startsWith("image/"))
                .map((image, index) => ({
                  id: image.media_asset_id,
                  url: mediaUrl(image.media_asset_id, "preview"),
                  thumbUrl: mediaUrl(image.media_asset_id, "thumbnail"),
                  alt: t("Original evidence {position}", {
                    position: image.position + 1,
                  }),
                  label: t("Original evidence {index}", { index: index + 1 }),
                })),
              media.media_asset_id,
            )}
          ><img
            src={mediaUrl(media.media_asset_id, "thumbnail")}
            alt={t("Original evidence {position}", {
              position: media.position + 1,
            })}
            loading="lazy"
          /></a
        >
      {/each}
    </div>
  {/if}

  {#if candidate.correction_note}
    <section class="correction-note" aria-label={t("Correction context")}>
      <strong>{t("Original context")}</strong>
      <p>{candidate.correction_note}</p>
    </section>
  {/if}

  <p
    class="correction-state-copy"
    role={candidate.state === "generating" ? "status" : undefined}
  >
    {correctionStateCopy(candidate)}
  </p>

  {#snippet diffRow(
    label: string,
    kind: string | null,
    state: string,
    before: unknown,
    candidate: unknown,
  )}
    <div class="correction-diff-row" role="row" data-diff-state={state}>
      <div role="rowheader">
        <strong
          >{label}{#if kind}
            <small>{kind}</small>{/if}</strong
        >
      </div>
      <!-- data-column labels the value when the columns stack on a phone. -->
      <span role="cell" data-column={t("Current")}
        >{correctionValue(before)}</span
      >
      <span role="cell" data-column={t("Proposed")}
        >{correctionValue(candidate)}</span
      >
      <small role="cell">{DIFF_STATES[state] ?? state}</small>
    </div>
  {/snippet}
  {#if diff}
    <details class="correction-diff" open={candidate.state === "proposed"}>
      <summary>{t("Compare baseline and candidate")}</summary>
      <div
        class="correction-diff-table"
        role="table"
        aria-label={t("Current values and proposed corrections")}
      >
        <div class="correction-diff-row correction-diff-head" role="row">
          <span role="columnheader">{t("Field")}</span>
          <span role="columnheader">{t("Current")}</span>
          <span role="columnheader">{t("Proposed")}</span>
          <span role="columnheader">{t("Status")}</span>
        </div>
        {#each diff.fields as entry (entry.key)}
          {@render diffRow(
            entry.label,
            null,
            entry.state,
            entry.before,
            entry.candidate,
          )}
        {/each}
        {#each diff.attributes as entry (entry.key)}
          {@render diffRow(
            entry.label,
            t("property"),
            entry.state,
            entry.before,
            entry.candidate,
          )}
        {/each}
        {@render diffRow(
          diff.taxonomy.label,
          null,
          diff.taxonomy.state,
          diff.taxonomy.before,
          diff.taxonomy.candidate,
        )}
        {@render diffRow(
          diff.tags.label,
          null,
          diff.tags.state,
          diff.tags.before,
          diff.tags.candidate,
        )}
      </div>
    </details>
  {/if}

  {#if candidate.state === "proposed" && draft}
    <section
      class="correction-overrides"
      aria-label={t("Reviewer overrides for {candidate}", {
        candidate: correctionTitle(candidate),
      })}
    >
      <div>
        <h3>{t("Adjust before accepting")} <small>{t("optional")}</small></h3>
        <p>
          {t(
            "Only edited values become reviewer overrides. Blank title or description deliberately removes that field.",
          )}
        </p>
      </div>
      <div class="correction-override-fields">
        <label class="field"
          ><span>{t("Title")}</span><input
            class="input"
            maxlength="1000"
            bind:value={draft.title}
          /></label
        >
        <label class="field"
          ><span>{t("Description")}</span><textarea
            class="textarea"
            rows="3"
            maxlength="20000"
            bind:value={draft.description}></textarea></label
        >
        <label class="field"
          ><span>{t("Tags")} <small>{t("comma-separated")}</small></span><input
            class="input"
            maxlength="3200"
            bind:value={draft.tags}
          /></label
        >
        <label class="field"
          ><span>{t("Review note")} <small>{t("optional")}</small></span
          ><textarea
            class="textarea"
            rows="2"
            maxlength="2000"
            bind:value={draft.note}></textarea></label
        >
      </div>
      {#if correctionErrors[candidate.id]}<p
          class="correction-error"
          role="alert"
        >
          {correctionErrors[candidate.id]}
        </p>{/if}
      <footer class="correction-actions">
        <button
          class="button"
          type="button"
          disabled={Boolean(correctionActionId)}
          onclick={() => decideCorrection(candidate, "reject")}
          ><ThumbsDown size={16} /> {t("Reject correction")}</button
        ><button
          class="button primary"
          type="button"
          disabled={Boolean(correctionActionId)}
          onclick={() => decideCorrection(candidate, "accept")}
          >{#if correctionActionId === candidate.id}<LoaderCircle
              class="spin"
              size={16}
            />{:else}<Check size={16} />{/if}
          {t("Accept correction")}</button
        >
      </footer>
    </section>
  {:else if candidate.state === "failed" || candidate.state === "stale"}
    <p class="correction-follow-up">
      {candidate.state === "stale"
        ? t("A new correction will use the record as it exists now.")
        : t(
            "Starting again creates a new review candidate; this failed one stays as history.",
          )}
    </p>
  {/if}
</article>

<style>
  .correction-card {
    min-width: 0;
    overflow: hidden;
  }
  .correction-heading {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 1rem;
    padding: 1rem;
    border-bottom: 1px solid var(--line);
    background: var(--raised);
  }
  .correction-heading > div {
    min-width: 0;
  }
  .correction-heading .eyebrow,
  .correction-heading h2,
  .correction-heading .small-copy {
    margin-left: 0;
  }
  .correction-heading h2 {
    margin-top: 0;
    margin-bottom: 0;
    overflow-wrap: anywhere;
  }
  .correction-heading .small-copy {
    margin-top: 0.25rem;
  }
  .correction-heading-actions {
    display: flex;
    flex: 0 0 auto;
    flex-wrap: wrap;
    align-items: center;
    justify-content: flex-end;
    gap: 0.5rem;
  }
  .correction-evidence {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 11rem), 1fr));
    gap: 0.6rem;
    padding: 0.9rem 1rem 0;
  }
  .correction-evidence a {
    display: block;
    min-width: 0;
    overflow: hidden;
    border-radius: 0.6rem;
    background: var(--raised);
  }
  .correction-evidence img {
    display: block;
    width: 100%;
    aspect-ratio: 4 / 3;
    object-fit: cover;
  }
  .correction-note,
  .correction-state-copy,
  .correction-follow-up {
    margin: 0.9rem 1rem 0;
    padding: 0.75rem 0.85rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    color: var(--muted);
    font-size: 0.75rem;
    overflow-wrap: anywhere;
  }
  .correction-note {
    background: var(--raised);
  }
  .correction-note strong {
    color: var(--ink);
    font-size: 0.7rem;
  }
  .correction-note p {
    margin: 0.3rem 0 0;
    white-space: pre-wrap;
  }
  .correction-state-copy {
    background: color-mix(in srgb, var(--accent-wash) 55%, var(--raised));
  }
  .correction-follow-up {
    margin-bottom: 1rem;
  }
  .correction-diff {
    margin: 0.9rem 1rem 0;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    overflow: hidden;
  }
  .correction-diff summary {
    padding: 0.75rem 0.85rem;
    color: var(--ink);
    cursor: pointer;
    font-size: 0.76rem;
    font-weight: 720;
  }
  .correction-diff-table {
    display: grid;
    border-top: 1px solid var(--line);
  }
  .correction-diff-row {
    display: grid;
    grid-template-columns:
      minmax(8rem, 0.5fr) minmax(0, 1fr) minmax(0, 1fr)
      8.5rem;
    gap: 0.65rem;
    align-items: start;
    padding: 0.65rem 0.85rem;
    border-bottom: 1px solid var(--line);
    font-size: 0.71rem;
  }
  .correction-diff-row:last-child {
    border-bottom: 0;
  }
  .correction-diff-head {
    padding-top: 0.5rem;
    padding-bottom: 0.5rem;
    background: var(--raised);
  }
  .correction-diff-head > span {
    color: var(--muted);
    font-size: 0.6rem;
    font-weight: 700;
    letter-spacing: 0.04em;
    text-transform: uppercase;
  }
  .correction-diff-row > span {
    min-width: 0;
    overflow-wrap: anywhere;
    color: var(--muted);
    white-space: pre-wrap;
  }
  .correction-diff-row > small {
    color: var(--muted);
    font-size: 0.62rem;
    text-transform: capitalize;
  }
  .correction-diff-row strong small {
    color: var(--muted);
    font-size: 0.6rem;
    font-weight: 500;
  }
  .correction-diff-row[data-diff-state="changed"] {
    background: color-mix(in srgb, var(--accent-wash) 52%, transparent);
  }
  .correction-diff-row[data-diff-state="added"] {
    background: color-mix(in srgb, var(--positive) 9%, transparent);
  }
  .correction-diff-row[data-diff-state="omitted"] {
    color: var(--muted);
  }
  .correction-overrides {
    display: grid;
    gap: 0.75rem;
    margin-top: 0.9rem;
    padding: 1rem;
    border-top: 1px solid var(--line);
  }
  .correction-overrides h3 {
    margin: 0;
    font-size: 0.85rem;
  }
  .correction-overrides h3 small {
    color: var(--muted);
    font-size: 0.65rem;
    font-weight: 500;
  }
  .correction-overrides p {
    margin: 0.25rem 0 0;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .correction-override-fields {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.65rem;
  }
  .correction-override-fields .field {
    display: grid;
    gap: 0.3rem;
    min-width: 0;
  }
  .correction-override-fields .field > span {
    color: var(--muted);
    font-size: 0.68rem;
    font-weight: 680;
  }
  .correction-override-fields .field small {
    font-weight: 400;
  }
  .correction-error {
    margin: 0;
    padding: 0.7rem;
    border: 1px solid var(--danger);
    border-radius: 0.6rem;
    background: var(--danger-wash);
    color: var(--danger);
    font-size: 0.74rem;
  }
  .correction-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.55rem;
  }
  @media (max-width: 820px) {
    .correction-heading {
      align-items: stretch;
      flex-direction: column;
    }
    .correction-heading-actions {
      align-self: flex-start;
      flex-wrap: wrap;
    }
    .correction-diff-row {
      grid-template-columns: minmax(7rem, 0.45fr) minmax(0, 1fr) minmax(0, 1fr);
    }
    .correction-diff-row > small {
      grid-column: 1 / -1;
    }
  }
  @media (max-width: 560px) {
    .correction-evidence,
    .correction-override-fields {
      grid-template-columns: 1fr;
      padding: 0.75rem;
    }
    .correction-actions {
      justify-content: stretch;
    }
    .correction-actions .button {
      flex: 1;
    }
    .correction-diff {
      margin-right: 0.75rem;
      margin-left: 0.75rem;
    }
    .correction-diff-row {
      grid-template-columns: 1fr;
      gap: 0.3rem;
    }
    .correction-diff-head {
      display: none;
    }
    .correction-diff-row > span[data-column]::before {
      display: block;
      margin-bottom: 0.08rem;
      color: var(--muted);
      font-size: 0.58rem;
      font-weight: 700;
      text-transform: uppercase;
      content: attr(data-column);
    }
  }
</style>
