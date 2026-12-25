<script lang="ts">
  import { resolve } from "$app/paths";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Sparkles from "@lucide/svelte/icons/sparkles";
  import type { DeferredReviewCapture } from "$lib/api/types";
  import { mediaUrl } from "$lib/api/client";
  import type { EvidenceLightboxImage } from "$lib/evidenceLightbox";
  import { t } from "$lib/i18n";
  import { kindName } from "$lib/i18n/builtInNames";

  const PROCESSING_STATES: Record<string, string> = {
    queued: t("queued"),
    pending: t("pending"),
    running: t("running"),
    completed: t("completed"),
    succeeded: t("succeeded"),
    failed: t("failed"),
    failed_permanent: t("failed permanently"),
    cancelled: t("cancelled"),
  };

  function processingStateLabel(state: string): string {
    return PROCESSING_STATES[state] ?? state.replaceAll("_", " ");
  }

  function nodeKindLabel(kind: string): string {
    const text = kind.replaceAll("_", " ");
    return kindName(text.charAt(0).toLocaleUpperCase() + text.slice(1));
  }

  interface Props {
    currentDeferredCapture: DeferredReviewCapture;
    deferredBusy: boolean;
    deferredContextNote: string;
    deferredCardHeading: HTMLHeadingElement | undefined;
    capturedAt: (capture: DeferredReviewCapture) => string;
    openReviewLightbox: (
      event: MouseEvent,
      images: EvidenceLightboxImage[],
      activeId: string,
    ) => void;
    skipDeferredCapture: () => void;
    processDeferredCapture: () => Promise<void>;
  }

  // Svelte permits one $props declaration; native bindings require a writable destructuring declaration.
  let {
    currentDeferredCapture,
    deferredBusy,
    deferredContextNote = $bindable(),
    deferredCardHeading = $bindable(),
    capturedAt,
    openReviewLightbox,
    skipDeferredCapture,
    processDeferredCapture,
  }: Props = $props();
</script>

<article class="card deferred-capture">
  <header class="deferred-heading">
    <div>
      <p class="eyebrow">
        {t("Captured {kind}", {
          kind: nodeKindLabel(currentDeferredCapture.node_kind),
        })}
      </p>
      <h2 tabindex="-1" bind:this={deferredCardHeading}>
        {currentDeferredCapture.node_title}
      </h2>
      <p class="muted small-copy">
        {t("Captured {capturedAt}", {
          capturedAt: capturedAt(currentDeferredCapture),
        })}
      </p>
    </div>
    <div class="deferred-heading-actions">
      {#if currentDeferredCapture.processing_run?.active}<span
          class="status-pill accent"
          >{t("Processing · {state}", {
            state: processingStateLabel(
              currentDeferredCapture.processing_run.state,
            ),
          })}</span
        >{/if}<a
        class="button small ghost"
        href={resolve("/catalogue/[id]", {
          id: currentDeferredCapture.node_id,
        })}>{t("Open item")}</a
      >
    </div>
  </header>
  {#if currentDeferredCapture.processing_run?.active}<p
      class="deferred-processing"
      role="status"
    >
      {t(
        "Classification is already running. This card will be ready to process again only after that run reaches a terminal state.",
      )}
    </p>{/if}
  {#if currentDeferredCapture.media.length}
    <div class="deferred-media" aria-label={t("Original captured evidence")}>
      {#each currentDeferredCapture.media as media (media.media_asset_id)}
        {#if media.mime_type.startsWith("image/")}<a
            class="deferred-image"
            href={media.content_url}
            rel="external"
            onclick={(event) =>
              openReviewLightbox(
                event,
                currentDeferredCapture.media
                  .filter((candidate) =>
                    candidate.mime_type.startsWith("image/"),
                  )
                  .map((candidate, index) => ({
                    id: candidate.media_asset_id,
                    url: mediaUrl(candidate.media_asset_id, "preview"),
                    thumbUrl: mediaUrl(candidate.media_asset_id, "thumbnail"),
                    alt: t("Captured evidence {position}", {
                      position: candidate.position + 1,
                    }),
                    label: t("Captured evidence {index}", { index: index + 1 }),
                  })),
                media.media_asset_id,
              )}
            ><img
              src={mediaUrl(media.media_asset_id, "thumbnail")}
              alt={t("Captured evidence {position}", {
                position: media.position + 1,
              })}
              loading="lazy"
            /></a
          >
        {:else if media.mime_type.startsWith("audio/")}<figure
            class="deferred-audio"
          >
            <figcaption>
              <strong>{t("Original audio")}</strong><small
                >{media.mime_type}</small
              >
            </figcaption>
            <audio
              controls
              preload="metadata"
              src={media.content_url}
              aria-label={t("Original audio evidence")}
            ></audio><a
              href={media.content_url}
              target="_blank"
              rel="external noreferrer">{t("Open original audio")}</a
            >
          </figure>
        {:else}<a
            class="button small"
            href={media.content_url}
            target="_blank"
            rel="external noreferrer"
            >{t("Open {mediaType}", { mediaType: media.mime_type })}</a
          >{/if}
      {/each}
    </div>
  {/if}
  {#if currentDeferredCapture.raw_user_text}<section
      class="deferred-note"
      aria-label={t("Captured note")}
    >
      <h3>{t("Captured note")}</h3>
      <p>{currentDeferredCapture.raw_user_text}</p>
    </section>{/if}
  {#if currentDeferredCapture.barcode_value}<p class="deferred-barcode">
      <strong>{t("Scanned code:")}</strong>
      {currentDeferredCapture.barcode_value}
    </p>{/if}
  <div class="deferred-context">
    <label for="deferred-context-note"
      >{t("Add context for classification")}
      <small>{t("optional")}</small></label
    >
    <textarea
      id="deferred-context-note"
      class="textarea"
      rows="3"
      maxlength="2000"
      disabled={deferredBusy || currentDeferredCapture.processing_run?.active}
      bind:value={deferredContextNote}
      aria-describedby="deferred-context-help"></textarea>
    <p id="deferred-context-help">
      {t(
        "A note helps this one classification run; it does not overwrite the original capture.",
      )}
    </p>
  </div>
  <footer class="deferred-actions">
    <button
      class="button ghost"
      type="button"
      disabled={deferredBusy}
      onclick={skipDeferredCapture}>{t("Skip")}</button
    ><button
      class="button primary"
      type="button"
      disabled={deferredBusy || currentDeferredCapture.processing_run?.active}
      onclick={processDeferredCapture}
      >{#if deferredBusy}<LoaderCircle class="spin" size={16} />{:else}<Sparkles
          size={16}
        />{/if}
      {t("Classify & next")}</button
    >
  </footer>
</article>

<style>
  .deferred-capture {
    min-width: 0;
    overflow: hidden;
  }
  .deferred-heading {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 1rem;
    padding: 1rem;
    border-bottom: 1px solid var(--line);
    background: var(--raised);
  }
  .deferred-heading > div {
    min-width: 0;
  }
  .deferred-heading .eyebrow {
    margin: 0 0 0.2rem;
  }
  .deferred-heading h2 {
    margin: 0;
    overflow-wrap: anywhere;
  }
  .deferred-heading .small-copy {
    margin: 0.25rem 0 0;
  }
  .deferred-heading-actions {
    display: flex;
    flex: 0 0 auto;
    align-items: center;
    gap: 0.5rem;
  }
  .deferred-processing {
    margin: 0;
    padding: 0.7rem 1rem;
    border-bottom: 1px solid var(--line);
    background: var(--accent-wash);
    color: var(--muted);
    font-size: 0.76rem;
  }
  .deferred-media {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 14rem), 1fr));
    gap: 0.7rem;
    padding: 1rem;
  }
  .deferred-image {
    display: block;
    min-width: 0;
    overflow: hidden;
    border-radius: 0.65rem;
    background: var(--raised);
  }
  .deferred-image img {
    display: block;
    width: 100%;
    aspect-ratio: 4 / 3;
    object-fit: cover;
  }
  .deferred-audio {
    display: grid;
    align-content: center;
    gap: 0.65rem;
    min-width: 0;
    margin: 0;
    padding: 0.85rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    background: var(--raised);
  }
  .deferred-audio figcaption {
    display: grid;
    gap: 0.15rem;
  }
  .deferred-audio small,
  .deferred-audio a {
    overflow-wrap: anywhere;
    color: var(--muted);
    font-size: 0.68rem;
  }
  .deferred-audio a {
    width: fit-content;
    color: var(--accent-ink);
    font-weight: 700;
  }
  .deferred-audio audio {
    display: block;
    width: 100%;
    min-width: 0;
    max-width: 100%;
  }
  .deferred-note {
    margin: 0;
    padding: 1rem;
    border-top: 1px solid var(--line);
    color: var(--muted);
  }
  .deferred-note h3 {
    margin: 0 0 0.35rem;
    color: var(--ink);
    font-size: 0.78rem;
  }
  .deferred-note p {
    margin: 0;
    overflow-wrap: anywhere;
    white-space: pre-wrap;
  }
  .deferred-barcode {
    margin: 0;
    padding: 0.7rem 1rem;
    border-top: 1px solid var(--line);
    color: var(--muted);
    font-size: 0.76rem;
    overflow-wrap: anywhere;
  }
  .deferred-barcode strong {
    color: var(--ink);
  }
  .deferred-context {
    display: grid;
    gap: 0.35rem;
    padding: 1rem;
    border-top: 1px solid var(--line);
  }
  .deferred-context label {
    color: var(--ink);
    font-size: 0.8rem;
    font-weight: 720;
  }
  .deferred-context label small,
  .deferred-context p {
    color: var(--muted);
    font-weight: 400;
  }
  .deferred-context p {
    margin: 0;
    font-size: 0.68rem;
  }
  .deferred-context .textarea {
    min-height: 5.6rem;
    resize: vertical;
  }
  .deferred-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.55rem;
    padding: 0.9rem 1rem 1rem;
    border-top: 1px solid var(--line);
  }
  @media (max-width: 820px) {
    .deferred-heading {
      align-items: stretch;
      flex-direction: column;
    }
    .deferred-heading-actions {
      align-self: flex-start;
      flex-wrap: wrap;
    }
  }
  @media (max-width: 560px) {
    .deferred-media {
      grid-template-columns: 1fr;
      padding: 0.75rem;
    }
    .deferred-actions {
      justify-content: stretch;
    }
    .deferred-actions .button {
      flex: 1;
    }
  }
</style>
