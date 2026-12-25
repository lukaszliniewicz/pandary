<script lang="ts">
  import { resolve } from "$app/paths";
  import { cropStatusCopy } from "$lib/cropDerivativeStatus";
  import RefreshCw from "@lucide/svelte/icons/refresh-cw";

  import type { CropDerivativeStatus } from "$lib/api/types";
  import { t } from "$lib/i18n";

  interface Props {
    status: CropDerivativeStatus;
    refreshing?: boolean;
    onrefresh?: () => void | Promise<void>;
  }

  const { status, refreshing = false, onrefresh }: Props = $props();

  const copy = $derived(cropStatusCopy(status));
  const showActivityLink = $derived(
    status.state === "fallback" || Boolean(status.outbox_event_id),
  );
</script>

<section
  class={`crop-derivative-status ${copy.tone}`}
  role="status"
  aria-label={copy.label}
  aria-live="polite"
  aria-atomic="true"
  aria-busy={refreshing}
>
  <div class="copy">
    <p class="eyebrow">{copy.label}</p>
    <h2>{copy.title}</h2>
    <p>{copy.detail}</p>
    {#if showActivityLink}
      <a href={resolve("/activity")}>{t("Open Activity")}</a>
    {/if}
  </div>
  {#if onrefresh}
    <button
      class="button small"
      type="button"
      disabled={refreshing}
      onclick={() => void onrefresh()}
    >
      <RefreshCw class={refreshing ? "spin" : ""} size={15} />
      {refreshing ? t("Refreshing") : t("Refresh")}
    </button>
  {/if}
</section>

<style>
  .crop-derivative-status {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 0.8rem;
    margin: 1rem 0;
    padding: 0.85rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
    background: var(--raised);
  }
  .copy {
    min-width: 0;
  }
  .eyebrow {
    margin: 0;
  }
  h2 {
    margin: 0.15rem 0;
    font-size: 0.92rem;
  }
  p:not(.eyebrow) {
    margin: 0.3rem 0 0;
    color: var(--muted);
    font-size: 0.75rem;
    line-height: 1.45;
  }
  a {
    display: inline-block;
    margin-top: 0.55rem;
    color: var(--accent-ink);
    font-size: 0.72rem;
    font-weight: 700;
  }
  .pending {
    border-color: color-mix(in srgb, var(--accent) 45%, var(--line));
  }
  .ready {
    border-color: color-mix(in srgb, var(--positive) 46%, var(--line));
  }
  .fallback {
    border-color: color-mix(in srgb, var(--warning) 52%, var(--line));
  }
  .superseded {
    border-color: color-mix(in srgb, var(--muted) 48%, var(--line));
  }
  @container (max-width: 32rem) {
    .crop-derivative-status {
      align-items: stretch;
      flex-direction: column;
    }
    .button {
      width: 100%;
      justify-content: center;
    }
  }
</style>
