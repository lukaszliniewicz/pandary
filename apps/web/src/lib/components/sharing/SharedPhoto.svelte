<!-- One photo behind a link, read when it comes into view. -->
<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import { onMount } from "svelte";
  import { openSharedPhoto } from "$lib/shareLinks";
  import { t } from "$lib/i18n";

  interface Props {
    secret: string;
    number: number;
    label: string;
  }

  const { secret, number, label }: Props = $props();

  let frame: HTMLElement;
  let address = $state("");
  let failed = $state(false);
  const request = new AbortController();

  onMount(() => {
    const seen = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) return;
        seen.disconnect();
        void load();
      },
      { rootMargin: "600px" },
    );
    seen.observe(frame);
    return () => {
      seen.disconnect();
      request.abort();
      if (address) URL.revokeObjectURL(address);
    };
  });

  async function load(): Promise<void> {
    failed = false;
    try {
      const photo = await openSharedPhoto(secret, number, request.signal);
      if (!request.signal.aborted) address = URL.createObjectURL(photo);
    } catch {
      failed = !request.signal.aborted;
    }
  }
</script>

<figure bind:this={frame} class:waiting={!address}>
  {#if address}
    <img src={address} alt={label} />
  {:else if failed}
    <p>{t("This photo could not be loaded.")}</p>
    <button class="button small" type="button" onclick={() => void load()}
      >{t("Try again")}</button
    >
  {:else}
    <p role="status">
      <LoaderCircle class="spin" size={18} />
      {t("Loading photo…")}
    </p>
  {/if}
</figure>

<style>
  figure {
    margin: 0;
  }
  img {
    display: block;
    max-width: 100%;
    max-height: 88dvh;
    margin: 0 auto;
    border-radius: 0.8rem;
  }
  .waiting {
    display: grid;
    aspect-ratio: 4 / 3;
    border-radius: 0.8rem;
    background: var(--paper);
    color: var(--muted);
    align-content: center;
    justify-items: center;
    gap: 0.7rem;
  }
  p {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin: 0;
  }
</style>
