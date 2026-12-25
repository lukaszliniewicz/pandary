<script lang="ts">
  import ZoomIn from "@lucide/svelte/icons/zoom-in";
  import { mediaUrl } from "$lib/api/client";
  import EvidenceLightbox from "$lib/components/EvidenceLightbox.svelte";
  import { t } from "$lib/i18n";

  interface Props {
    /** The photo to enlarge, usually the record's cover. */
    mediaId: string;
    /** The record's name, for the button's label and the image description. */
    title: string;
    /** Positions the button over a thumbnail; the caller owns placement. */
    class?: string;
  }

  const { mediaId, title, class: className = "" }: Props = $props();

  let open = $state(false);
  let button = $state<HTMLButtonElement>();
</script>

<button
  bind:this={button}
  class={`quick-look ${className}`}
  type="button"
  aria-label={t("Enlarge the photo of {title}", { title })}
  title={t("Enlarge photo")}
  onclick={(event) => {
    event.preventDefault();
    event.stopPropagation();
    open = true;
  }}><ZoomIn size={15} /></button
>
{#if open}
  <EvidenceLightbox
    images={[
      {
        id: mediaId,
        url: mediaUrl(mediaId, "preview"),
        alt: t("Photo of {title}", { title }),
        label: title,
      },
    ]}
    returnFocus={button}
    onclose={() => (open = false)}
  />
{/if}

<style>
  .quick-look {
    display: grid;
    width: 1.75rem;
    height: 1.75rem;
    padding: 0;
    place-items: center;
    border: 0;
    border-radius: 0.45rem;
    background: color-mix(in srgb, var(--paper) 82%, transparent);
    box-shadow: 0 1px 3px rgb(0 0 0 / 0.2);
    color: var(--ink);
    cursor: zoom-in;
    backdrop-filter: blur(2px);
  }
  .quick-look:hover {
    background: var(--paper);
  }
  .quick-look:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
</style>
