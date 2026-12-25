<script lang="ts">
  import type { TranscriptHistoryEntry } from "$lib/api/types";
  import {
    transcriptKindLabel,
    transcriptStateLabel,
    transcriptProvenance,
  } from "$lib/transcriptHistory";
  import { locale, t } from "$lib/i18n";
  interface Props {
    entries: TranscriptHistoryEntry[];
    history: TranscriptHistoryEntry[];
    observationId?: string;
  }
  const { entries, history, observationId }: Props = $props();
</script>

{#if observationId !== undefined}
  <section
    class="transcript-history"
    aria-labelledby={`transcript-history-${observationId}`}
  >
    <div class="transcript-history-heading">
      <h3 id={`transcript-history-${observationId}`}>
        {t("Transcript history")}
      </h3>
      <p>{t("Derived from this original capture.")}</p>
    </div>
    {#each entries as transcript (transcript.id)}
      <article class="transcript-entry">
        <div class="transcript-entry-header">
          <h4>{transcriptKindLabel(transcript)}</h4>
          <span
            class:warning={transcript.review_state === "rejected"}
            class="status-pill"
            >{transcriptStateLabel(transcript, history)}</span
          >
        </div>
        <p>{transcript.value || t("No transcript content.")}</p>
        <small
          >{transcriptProvenance(transcript)} · {new Date(
            transcript.created_at,
          ).toLocaleString(locale())}</small
        >
      </article>
    {/each}
  </section>
{:else}
  <section
    class="card unmatched-transcripts"
    aria-labelledby="unmatched-transcript-history-title"
  >
    <div class="card-header">
      <div>
        <h2 id="unmatched-transcript-history-title">
          {t("Transcript provenance")}
        </h2>
        <p class="muted small-copy">
          {t(
            "These transcript entries remain attributable, but their original capture is not in this response.",
          )}
        </p>
      </div>
    </div>
    <div class="transcript-history">
      {#each entries as transcript (transcript.id)}
        <article class="transcript-entry">
          <div class="transcript-entry-header">
            <h3>{transcriptKindLabel(transcript)}</h3>
            <span
              class:warning={transcript.review_state === "rejected"}
              class="status-pill"
              >{transcriptStateLabel(transcript, history)}</span
            >
          </div>
          <p>{transcript.value || t("No transcript content.")}</p>
          <small
            >{transcriptProvenance(transcript)} · {new Date(
              transcript.created_at,
            ).toLocaleString(locale())}</small
          >
        </article>
      {/each}
    </div>
  </section>
{/if}

<style>
  .transcript-history {
    display: grid;
    gap: 0.55rem;
    padding: 1rem;
    border-top: 1px solid var(--line);
  }
  .unmatched-transcripts {
    display: grid;
    gap: 0.2rem;
    margin-top: 0.8rem;
    overflow: hidden;
  }
  .unmatched-transcripts .card-header {
    padding-bottom: 0.65rem;
  }
  .transcript-history-heading {
    display: grid;
    gap: 0.2rem;
  }
  .transcript-history-heading h3,
  .transcript-entry h3,
  .transcript-entry h4 {
    margin: 0;
    color: var(--ink);
    font-size: 0.78rem;
  }
  .transcript-history-heading p {
    margin: 0;
    color: var(--muted);
    font-size: 0.68rem;
  }
  .transcript-entry {
    display: grid;
    gap: 0.35rem;
    min-width: 0;
    padding: 0.7rem;
    border: 1px solid var(--line);
    border-radius: 0.6rem;
    background: var(--raised);
  }
  .transcript-entry-header {
    display: flex;
    min-width: 0;
    align-items: center;
    justify-content: space-between;
    gap: 0.55rem;
  }
  .transcript-entry p {
    margin: 0;
    overflow-wrap: anywhere;
    white-space: pre-wrap;
  }
  .transcript-entry small {
    color: var(--muted);
    font-size: 0.65rem;
    overflow-wrap: anywhere;
  }
</style>
