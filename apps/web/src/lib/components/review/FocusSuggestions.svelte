<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import { resolve } from "$app/paths";
  import { api } from "$lib/api/client";
  import { submitReviewDecisions } from "$lib/api/reviewDecisions";
  import type { ReviewInbox, ReviewProposal } from "$lib/api/types";
  import { formatProposalValue } from "$lib/proposalValue";
  import { notify } from "$lib/stores/toasts";
  import Rich from "$lib/components/Rich.svelte";
  import { rich, t } from "$lib/i18n";
  import { propertyName } from "$lib/i18n/builtInNames";

  const FIELD_LABELS: Record<string, string> = {
    title: t("Title"),
    description: t("Description"),
    search_description: t("Search description"),
  };

  interface Props {
    nodeId: string;
    /** Reports how many suggestions are still undecided, after every change. */
    oncount?: (remaining: number) => void;
    /** Reports the suggestions decided here, so the Suggestions list drops them. */
    ondecided?: (ids: string[]) => void;
    /** Leaves Focus review properly when a link opens the full Suggestions list. */
    onexit?: (event: MouseEvent) => void;
  }

  const { nodeId, oncount, ondecided, onexit }: Props = $props();

  let suggestions = $state<ReviewProposal[]>([]);
  let loading = $state(true);
  let busy = $state(false);
  let failed = $state(false);
  let generation = 0;

  /** Splits need the split editor, and documents their own page. */
  const decidable = $derived(
    suggestions.filter(
      (proposal) =>
        proposal.subject_type !== "decomposition" &&
        proposal.subject_type !== "document",
    ),
  );
  const elsewhere = $derived(suggestions.length - decidable.length);

  $effect(() => {
    void load(nodeId);
  });

  async function load(id: string): Promise<void> {
    const current = ++generation;
    loading = true;
    failed = false;
    try {
      const inbox = await api<ReviewInbox>(
        `/review?node_id=${encodeURIComponent(id)}&limit=100`,
      );
      if (current !== generation) return;
      suggestions = inbox.proposals;
    } catch {
      if (current !== generation) return;
      suggestions = [];
      failed = true;
    } finally {
      if (current === generation) {
        loading = false;
        oncount?.(decidable.length);
      }
    }
  }

  function label(proposal: ReviewProposal): string {
    const builtIn = FIELD_LABELS[proposal.field_key];
    if (builtIn) return builtIn;
    const text = proposal.field_key.replaceAll("_", " ");
    return propertyName(text.charAt(0).toLocaleUpperCase() + text.slice(1));
  }

  function value(proposal: ReviewProposal): string {
    const shown = formatProposalValue(proposal.value).text;
    return proposal.unit ? `${shown} ${proposal.unit}` : shown;
  }

  /** Accepts or rejects these suggestions; true when every one was decided. */
  export async function decide(
    items: readonly ReviewProposal[],
    decision: "accept" | "reject",
  ): Promise<boolean> {
    if (!items.length || busy) return false;
    busy = true;
    try {
      const result = await submitReviewDecisions(
        items.map((proposal) => ({
          proposal_id: proposal.id,
          subject_type: proposal.subject_type,
          decision,
          note: null,
        })),
      );
      const decided = items.map((proposal) => proposal.id);
      suggestions = suggestions.filter(
        (proposal) => !decided.includes(proposal.id),
      );
      oncount?.(decidable.length);
      ondecided?.(decided);
      notify(
        decision === "accept"
          ? t(
              "Accepted {decided, plural, one {# suggestion} other {# suggestions}}.",
              { decided: result.decided },
            )
          : t(
              "Rejected {decided, plural, one {# suggestion} other {# suggestions}}.",
              { decided: result.decided },
            ),
        "positive",
      );
      window.dispatchEvent(new CustomEvent("pandary:review-changed"));
      return true;
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not record the review decision"),
        "danger",
      );
      await load(nodeId);
      return false;
    } finally {
      busy = false;
    }
  }

  /** Accepts every suggestion this panel can decide. */
  export function acceptAll(): Promise<boolean> {
    return decide(decidable, "accept");
  }
</script>

<section
  class="focus-suggestions"
  aria-label={t("Suggestions for this record")}
  aria-busy={loading || busy}
>
  <header>
    <h3>{t("Suggestions")}</h3>
    {#if decidable.length > 1}
      <div class="focus-suggestions-bulk">
        <button
          class="button small ghost"
          type="button"
          disabled={busy}
          onclick={() => {
            if (
              window.confirm(
                t("Reject all {count} suggestions for this record?", {
                  count: decidable.length,
                }),
              )
            )
              void decide(decidable, "reject");
          }}>{t("Reject all")}</button
        >
        <button
          class="button small"
          type="button"
          disabled={busy}
          onclick={() => void decide(decidable, "accept")}
          ><Check size={15} /> {t("Accept all")}</button
        >
      </div>
    {/if}
  </header>
  {#if loading}
    <p class="focus-suggestions-note">
      <LoaderCircle class="spin" size={15} />
      {t("Loading suggestions…")}
    </p>
  {:else if failed}
    <p class="focus-suggestions-note">
      <Rich
        parts={rich(
          "The suggestions could not be loaded. <link>Open Suggestions</link>",
        )}
        >{#snippet link(text)}<a href={resolve("/review")} onclick={onexit}
            >{text}</a
          >{/snippet}</Rich
      >
    </p>
  {:else if !decidable.length && !elsewhere}
    <p class="focus-suggestions-note">
      {t("Every suggestion here is decided.")}
    </p>
  {:else}
    <ul>
      {#each decidable as proposal (proposal.id)}
        <li>
          <span class="focus-suggestion-copy">
            <small>{label(proposal)}</small>
            <strong>{value(proposal)}</strong>
          </span>
          {#if proposal.confidence !== null}<span
              class="focus-suggestion-confidence"
              title={t("How sure processing was")}
              >{Math.round(proposal.confidence * 100)}%</span
            >{/if}
          <span class="focus-suggestion-actions">
            <button
              class="icon-button small"
              type="button"
              aria-label={t("Reject {field}: {shown}", {
                field: label(proposal),
                shown: value(proposal),
              })}
              title={t("Reject")}
              disabled={busy}
              onclick={() => void decide([proposal], "reject")}
              ><X size={16} /></button
            >
            <button
              class="icon-button small accept"
              type="button"
              aria-label={t("Accept {field}: {shown}", {
                field: label(proposal),
                shown: value(proposal),
              })}
              title={t("Accept")}
              disabled={busy}
              onclick={() => void decide([proposal], "accept")}
              ><Check size={16} /></button
            >
          </span>
        </li>
      {/each}
    </ul>
    {#if elsewhere}
      <p class="focus-suggestions-note">
        <Rich
          parts={rich(
            "{elsewhere, plural, one {A split or document suggestion needs the full view.} other {# split or document suggestions need the full view.}} <link>Open Suggestions</link>",
            { elsewhere },
          )}
          >{#snippet link(text)}<a href={resolve("/review")} onclick={onexit}
              >{text}</a
            >{/snippet}</Rich
        >
      </p>
    {/if}
  {/if}
</section>

<style>
  .focus-suggestions {
    display: grid;
    gap: 0.55rem;
    padding: 0.8rem 0.9rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
    background: var(--raised);
  }
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.6rem;
  }
  h3 {
    margin: 0;
    font-size: 0.88rem;
  }
  .focus-suggestions-bulk {
    display: flex;
    gap: 0.35rem;
  }
  ul {
    display: grid;
    margin: 0;
    padding: 0;
    list-style: none;
  }
  li {
    display: flex;
    align-items: center;
    gap: 0.6rem;
    padding: 0.4rem 0;
    border-top: 1px solid var(--line);
  }
  li:first-child {
    border-top: 0;
  }
  .focus-suggestion-copy {
    display: grid;
    min-width: 0;
    flex: 1;
    gap: 0.05rem;
  }
  .focus-suggestion-copy small {
    color: var(--muted);
    font-size: 0.7rem;
    font-weight: 650;
  }
  .focus-suggestion-copy strong {
    overflow-wrap: anywhere;
    font-size: 0.86rem;
    font-weight: 620;
  }
  .focus-suggestion-confidence {
    color: var(--faint);
    font-size: 0.72rem;
    font-variant-numeric: tabular-nums;
  }
  .focus-suggestion-actions {
    display: flex;
    gap: 0.25rem;
  }
  .focus-suggestion-actions .accept {
    color: var(--accent);
  }
  .focus-suggestions-note {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.35rem;
    margin: 0;
    color: var(--muted);
    font-size: 0.8rem;
  }
</style>
