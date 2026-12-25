<!--
  A plan somebody can say yes to: one sentence, the records it means, a question for each
  part the assistant was unsure about, and everything else it would change.
-->
<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import PackageOpen from "@lucide/svelte/icons/package-open";
  import RefreshCw from "@lucide/svelte/icons/refresh-cw";
  import { tick } from "svelte";
  import { resolve } from "$app/paths";
  import { mediaUrl } from "$lib/api/client";
  import type {
    CatalogueRequest,
    RequestPart,
    RequestRecord,
  } from "$lib/api/types";
  import { failureReason } from "$lib/components/LoadError.svelte";
  import { recordTitle } from "$lib/recordTitle";
  import {
    answeredElsewhere,
    answerRequest,
    dropRequest,
    notTakenBack,
    planOutdated,
    recordName,
    whereFrom,
  } from "$lib/requests";
  import { notify } from "$lib/stores/toasts";
  import { t } from "$lib/i18n";

  interface Props {
    request: CatalogueRequest;
    /** On the page of its own record, which needs no picture and no link to itself. */
    here?: boolean;
    /** Reads the requests again, after an answer or because somebody else gave one. */
    onchange: () => void | Promise<void>;
  }
  const { request, here = false, onchange }: Props = $props();

  let busy = $state(false);
  let returning = $state(false);
  let words = $state("");
  let problem = $state("");
  let field = $state<HTMLTextAreaElement>();
  let otherAnswer = $state<HTMLButtonElement>();
  /** For an unsure part, by its position: how often "Another one" was pressed. */
  let turns = $state<Record<number, number>>({});

  const plan = $derived(request.plan);
  const photo = $derived(request.photo_ids[0] ?? request.record.photo_id);
  const candidates = (part: RequestPart): RequestRecord[] => [
    part.record,
    ...part.others,
  ];
  const chosen = (part: RequestPart, position: number): RequestRecord => {
    const all = candidates(part);
    return all[(turns[position] ?? 0) % all.length]!;
  };

  async function attempt(work: () => Promise<void>): Promise<void> {
    if (busy) return;
    [busy, problem] = [true, ""];
    try {
      await work();
      await onchange();
    } catch (error) {
      if (planOutdated(error)) {
        notify(
          t(
            "Something in it changed in the meantime, so nothing was done. Your assistant will look at it again.",
          ),
          "warning",
          10_000,
        );
        await onchange();
      } else if (answeredElsewhere(error)) {
        notify(t("Somebody answered it in the meantime."), "warning");
        await onchange();
      } else problem = failureReason(error);
    } finally {
      busy = false;
    }
  }

  const run = (): Promise<void> =>
    attempt(async () => {
      const picks = Object.fromEntries(
        (plan?.parts ?? []).flatMap((part, position) =>
          part.sure ? [] : [[position, chosen(part, position).id]],
        ),
      );
      const done = await answerRequest(request, "do", { picks });
      const undo = async (): Promise<void> => {
        try {
          await answerRequest(done, "undo");
        } catch (error) {
          notify(notTakenBack(error), "danger");
        }
        await onchange();
      };
      notify(
        t("“{title}” is done.", {
          title: recordTitle(done.record.title, t("Your request")),
        }),
        "positive",
        10_000,
        done.can_undo
          ? { label: t("Undo"), run: () => void undo() }
          : undefined,
      );
    });

  const sendBack = (): Promise<void> =>
    attempt(async () => {
      await answerRequest(request, "return", { words: words.trim() });
      notify(t("Sent back to your assistant."), "positive");
    });

  const drop = (): Promise<void> =>
    attempt(async () => {
      await dropRequest(request);
      notify(t("Request dropped. The photo and the words stay."), "positive");
    });

  async function notLikeThis(): Promise<void> {
    returning = true;
    await tick();
    field?.focus();
  }

  async function cancel(): Promise<void> {
    returning = false;
    await tick();
    otherAnswer?.focus();
  }
</script>

{#snippet picture(id: string | null, size: number)}
  <span class="photo">
    {#if id}<img src={mediaUrl(id, "thumbnail")} alt="" />{:else}<PackageOpen
        {size}
      />{/if}
  </span>
{/snippet}

{#if plan}
  <article class="card request" class:here aria-label={plan.summary}>
    {#if !here}
      <a
        class="thing"
        href={resolve("/catalogue/[id]", { id: request.record.id })}
        aria-label={t("Open {record}", { record: recordName(request.record) })}
        >{@render picture(photo, 26)}</a
      >
    {/if}
    <div class="body">
      <h2>{plan.summary}</h2>
      {#if request.words}<p class="words">“{request.words}”</p>{/if}

      <!-- What the sentence stands for: the chosen records, so that a wrong one is seen. -->
      {#if plan.name && plan.place}
        <p>
          {t("“{name}” in {place}", { name: plan.name, place: plan.place })}
        </p>
      {:else if plan.name}
        <p>“{plan.name}”</p>
      {:else if plan.place}
        <p>{t("in {place}", { place: plan.place })}</p>
      {/if}
      {#if plan.parts.some(({ sure }) => sure)}
        <ul class="uses">
          {#each plan.parts as part, position (position)}
            {#if part.sure}
              <li>
                {@render picture(part.record.photo_id, 18)}
                <span
                  ><a href={resolve("/catalogue/[id]", { id: part.record.id })}
                    >{recordName(part.record)}</a
                  >
                  <small>{whereFrom(part, part.record)}</small></span
                >
              </li>
            {/if}
          {/each}
        </ul>
      {/if}

      {#each plan.parts as part, position (position)}
        {#if !part.sure}
          {@const record = chosen(part, position)}
          <div class="question">
            {@render picture(record.photo_id, 20)}
            <p aria-live="polite">
              <span>{t("Is this the {said}?", { said: part.said })}</span>
              <a href={resolve("/catalogue/[id]", { id: record.id })}
                >{recordName(record)}</a
              >
              <small>{whereFrom(part, record)}</small>
            </p>
            {#if part.others.length}<button
                class="button small"
                type="button"
                disabled={busy}
                aria-label={t("Another one for the {said}", {
                  said: part.said,
                })}
                onclick={() =>
                  (turns = {
                    ...turns,
                    [position]: (turns[position] ?? 0) + 1,
                  })}><RefreshCw size={15} /> {t("Another one")}</button
              >{/if}
          </div>
        {/if}
      {/each}

      {#if plan.also.length}
        <div class="also">
          <strong>{t("Other changes")}</strong>
          <ul>
            {#each plan.also as change, position (position)}
              <li>
                {#if change.record}<a
                    href={resolve("/catalogue/[id]", { id: change.record.id })}
                    >{recordName(change.record)}</a
                  >:{/if}
                {change.what}
              </li>
            {/each}
          </ul>
        </div>
      {/if}

      {#if problem}<p class="problem" role="alert">{problem}</p>{/if}
      {#if returning}
        <form
          onsubmit={(event) => {
            event.preventDefault();
            void sendBack();
          }}
        >
          <label class="field"
            ><span>{t("What should be different?")}</span><textarea
              class="textarea"
              bind:this={field}
              bind:value={words}
              rows="2"
              maxlength="2000"
              disabled={busy}
              placeholder={t("The pressure sensor is the smaller one.")}
            ></textarea></label
          >
          <div class="actions">
            <button
              class="button primary"
              type="submit"
              disabled={busy || !words.trim()}>{t("Send back")}</button
            >
            <button
              class="button ghost"
              type="button"
              disabled={busy}
              onclick={() => void cancel()}>{t("Cancel")}</button
            >
            <button
              class="button ghost drop"
              type="button"
              disabled={busy}
              onclick={() => void drop()}>{t("Drop the request")}</button
            >
          </div>
        </form>
      {:else}
        <div class="actions">
          <button
            class="button primary"
            type="button"
            disabled={busy}
            onclick={() => void run()}
            >{#if busy}<LoaderCircle class="spin" size={16} />{:else}<Check
                size={16}
              />{/if}
            {t("Do it")}</button
          >
          <button
            class="button ghost"
            type="button"
            disabled={busy}
            bind:this={otherAnswer}
            onclick={() => void notLikeThis()}>{t("Not like this")}</button
          >
        </div>
      {/if}
    </div>
  </article>
{/if}

<style>
  .request {
    display: grid;
    grid-template-columns: 6.5rem minmax(0, 1fr);
    align-items: start;
    gap: 1.1rem;
    padding: 1.1rem;
  }
  .request.here {
    grid-template-columns: minmax(0, 1fr);
  }
  .body {
    display: grid;
    min-width: 0;
    gap: 0.7rem;
    overflow-wrap: anywhere;
  }
  h2,
  p {
    margin: 0;
  }
  h2 {
    font-size: 1.05rem;
    line-height: 1.35;
  }
  .words {
    display: -webkit-box;
    overflow: hidden;
    color: var(--muted);
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
  }
  .photo {
    display: grid;
    width: 100%;
    aspect-ratio: 1;
    place-items: center;
    overflow: hidden;
    border-radius: 0.6rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .photo img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .question {
    display: grid;
    grid-template-columns: 4.2rem minmax(0, 1fr) auto;
    align-items: center;
    gap: 0.5rem 0.85rem;
    padding: 0.6rem;
    border: 1px solid var(--line-strong);
    border-radius: 0.75rem;
  }
  .question p {
    display: grid;
  }
  .question a,
  .also a {
    text-decoration: underline;
    text-underline-offset: 0.18em;
  }
  .uses a {
    font-weight: 600;
    text-decoration: underline;
    text-underline-offset: 0.18em;
  }
  small {
    color: var(--muted);
  }
  ul {
    margin: 0;
    padding: 0;
    list-style: none;
  }
  .also {
    padding-left: 0.8rem;
    border-left: 3px solid var(--warning);
  }
  .actions {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
  }
  .drop {
    margin-left: auto;
    color: var(--danger);
  }
  form {
    display: grid;
    gap: 0.6rem;
  }
  .problem {
    color: var(--danger);
  }
  .uses {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(15rem, 1fr));
    gap: 0.5rem 1rem;
  }
  .uses li {
    display: grid;
    grid-template-columns: 2.6rem minmax(0, 1fr);
    align-items: center;
    gap: 0.7rem;
  }
  .uses small {
    display: block;
  }
  @media (max-width: 560px) {
    .request {
      grid-template-columns: 5rem minmax(0, 1fr);
      align-items: center;
      gap: 0.75rem;
    }
    .body {
      display: contents;
    }
    .body > * {
      grid-column: 1 / -1;
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .request:not(.here) h2 {
      grid-column: 2;
    }
    .question {
      grid-template-columns: 3.4rem minmax(0, 1fr);
    }
    .question .button {
      grid-column: 1 / -1;
    }
  }
</style>
