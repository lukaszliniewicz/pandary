<!--
  What a view shows when its data could not be read.

  A first load that fails shows this in place of the content, never the empty
  state: "nothing here" must mean the server said so. A refresh that fails keeps
  the content on screen and shows this above it, with `stale` set, so the reader
  knows what they see may be out of date.
-->
<script lang="ts" module>
  /** The reason to show for a failed read; never empty, so the error shows. */
  export function failureReason(error: unknown): string {
    return error instanceof Error && error.message
      ? error.message
      : t("The server gave no reason.");
  }
</script>

<script lang="ts">
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import { t } from "$lib/i18n";

  interface Props {
    /** What went wrong: "Could not load the queue." */
    message: string;
    /** The server's or the client's reason, shown after the summary. */
    reason?: string;
    onretry: () => void;
    retrying?: boolean;
    /** Older data is still on screen. */
    stale?: boolean;
  }

  const {
    message,
    reason = "",
    onretry,
    retrying = false,
    stale = false,
  }: Props = $props();

  const summary = $derived(
    stale ? `${message} ${t("What you see may be out of date.")}` : message,
  );
</script>

<div class="load-error" role="alert">
  <CircleAlert size={18} aria-hidden="true" />
  <p>
    <strong>{summary}</strong>
    {#if reason && reason !== summary}<span>{reason}</span>{/if}
  </p>
  <button
    class="button small"
    type="button"
    disabled={retrying}
    onclick={onretry}
    >{#if retrying}<LoaderCircle class="spin" size={14} />{/if}
    {t("Retry")}</button
  >
</div>

<style>
  .load-error {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr) auto;
    align-items: center;
    gap: 0.7rem;
    padding: 0.75rem 0.85rem;
    border: 1px solid color-mix(in srgb, var(--danger) 28%, var(--line));
    border-radius: 0.65rem;
    background: var(--danger-wash);
    color: var(--danger);
  }
  p {
    display: grid;
    gap: 0.15rem;
    margin: 0;
    font-size: 0.82rem;
  }
  strong {
    font-weight: 600;
  }
  span {
    color: var(--ink);
    overflow-wrap: anywhere;
  }
  @media (max-width: 560px) {
    .load-error {
      grid-template-columns: auto minmax(0, 1fr);
    }
    .button {
      grid-column: 2;
      justify-self: start;
    }
  }
</style>
