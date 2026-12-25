<script lang="ts">
  import { resolve } from "$app/paths";
  import CheckCircle2 from "@lucide/svelte/icons/check-circle-2";
  import X from "@lucide/svelte/icons/x";

  import {
    splitCropPreparationCopy,
    type SplitSuccessSummary,
  } from "$lib/splitSuccess";
  import { t } from "$lib/i18n";

  interface Props {
    summary: SplitSuccessSummary;
    ondismiss?: () => void;
  }

  const { summary, ondismiss }: Props = $props();
</script>

<section
  class="split-success-notice"
  aria-live="polite"
  aria-atomic="true"
  aria-label={t("Split completed")}
>
  <CheckCircle2 aria-hidden="true" size={20} />
  <div class="copy">
    <p class="eyebrow">{t("Split complete")}</p>
    <h2>
      {t(
        "Created {resultCount, plural, one {# catalogue record} other {# catalogue records}}",
        { resultCount: summary.resultCount },
      )}
    </h2>
    <p>{splitCropPreparationCopy(summary)}</p>
    <div class="result-links" aria-label={t("Created catalogue records")}>
      {#each summary.resultNodeIds as resultNodeId (resultNodeId)}
        <a
          href={resolve(`/catalogue/${encodeURIComponent(resultNodeId)}`)}
          aria-label={t("Open result {resultNodeId}", { resultNodeId })}
          >{t("Open result {resultNodeId}", {
            resultNodeId: resultNodeId.slice(0, 8),
          })}</a
        >
      {/each}
    </div>
    {#if summary.omittedResultCount}
      <p class="muted">
        {t(
          "{omittedResultCount, plural, one {# additional result is available in the catalogue.} other {# additional results are available in the catalogue.}}",
          { omittedResultCount: summary.omittedResultCount },
        )}
      </p>
    {/if}
  </div>
  {#if ondismiss}
    <button
      class="icon-button"
      type="button"
      aria-label={t("Dismiss split summary")}
      onclick={ondismiss}
    >
      <X size={16} />
    </button>
  {/if}
</section>

<style>
  .split-success-notice {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr) auto;
    gap: 0.7rem;
    margin: 1rem 0;
    padding: 0.85rem;
    border: 1px solid color-mix(in srgb, var(--positive) 46%, var(--line));
    border-radius: 0.75rem;
    background: color-mix(in srgb, var(--positive) 10%, var(--raised));
    color: var(--positive);
  }
  .copy {
    min-width: 0;
    color: var(--ink);
  }
  .eyebrow {
    margin: 0;
    color: var(--positive);
  }
  h2 {
    margin: 0.15rem 0;
    font-size: 0.92rem;
  }
  p {
    margin: 0.3rem 0 0;
    color: var(--muted);
    font-size: 0.75rem;
    line-height: 1.45;
  }
  .result-links {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
    margin-top: 0.65rem;
  }
  .result-links a {
    min-width: 0;
    padding: 0.38rem 0.55rem;
    border: 1px solid var(--line);
    border-radius: 0.5rem;
    background: var(--raised);
    color: var(--accent-ink);
    font-size: 0.72rem;
    font-weight: 700;
    overflow-wrap: anywhere;
  }
  .muted {
    font-size: 0.68rem;
  }
  .icon-button {
    align-self: start;
  }
  @media (max-width: 32rem) {
    .split-success-notice {
      grid-template-columns: auto minmax(0, 1fr);
    }
    .split-success-notice > .icon-button {
      grid-column: 2;
      justify-self: end;
    }
  }
</style>
