<script lang="ts">
  import ImageIcon from "@lucide/svelte/icons/image";
  import { mediaUrl } from "$lib/api/client";
  import type { FocusReviewSlide } from "$lib/api/types";
  import { t } from "$lib/i18n";

  interface Props {
    slides: readonly FocusReviewSlide[];
    activeSlideId: string | null;
    busy: boolean;
    onselect: (slide: FocusReviewSlide) => void;
  }

  const { slides, activeSlideId, busy, onselect }: Props = $props();
</script>

<nav
  class="focus-rail"
  aria-label={t("Focus review filmstrip")}
  data-focus-rail-size={slides.length}
>
  {#each slides as slide (slide.slide_id)}
    {@const thumbnail = slide.media.find((media) =>
      media.mime_type.startsWith("image/"),
    )}
    <button
      class:current={slide.slide_id === activeSlideId}
      type="button"
      aria-current={slide.slide_id === activeSlideId ? "true" : undefined}
      aria-label={t("Open {nodeTitle}", { nodeTitle: slide.node_title })}
      disabled={busy}
      onclick={() => onselect(slide)}
    >
      {#if thumbnail}<img
          src={mediaUrl(thumbnail.media_asset_id, "thumbnail")}
          alt=""
          loading="lazy"
        />{:else}<ImageIcon class="focus-rail-placeholder" size={18} />{/if}
      <span>{slide.node_title}</span>
    </button>
  {/each}
</nav>

<style>
  .focus-rail {
    display: flex;
    flex: 1 1 auto;
    justify-content: center;
    min-width: 0;
    gap: 0.3rem;
    overflow-x: auto;
    overscroll-behavior-inline: contain;
    scrollbar-width: none;
  }
  .focus-rail button {
    display: grid;
    flex: 0 0 3.9rem;
    gap: 0.2rem;
    min-width: 0;
    padding: 0.2rem;
    border: 1px solid transparent;
    border-radius: 0.5rem;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
    font: inherit;
    text-align: left;
  }
  /* Only the picture is dimmed; faded labels were too faint to read. */
  .focus-rail
    button:not(.current, :hover)
    :global(:is(img, .focus-rail-placeholder)) {
    opacity: 0.72;
  }
  .focus-rail button:hover:not(:disabled) {
    background: var(--raised);
  }
  .focus-rail button.current {
    border-color: var(--accent);
    background: var(--accent-wash);
    color: var(--ink);
  }
  .focus-rail button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  .focus-rail img,
  .focus-rail :global(.focus-rail-placeholder) {
    display: block;
    width: 100%;
    height: 2.3rem;
    border-radius: 0.35rem;
    object-fit: cover;
  }
  .focus-rail :global(.focus-rail-placeholder) {
    padding: 0.6rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .focus-rail span {
    overflow: hidden;
    font-size: 0.6rem;
    line-height: 1.2;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  @media (max-width: 720px) {
    .focus-rail {
      justify-content: flex-start;
    }
    .focus-rail span {
      display: none;
    }
  }
</style>
