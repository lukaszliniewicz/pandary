<!-- What a link shows to somebody without an account. -->
<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import { onDestroy, onMount } from "svelte";
  import { ApiError } from "$lib/api/client";
  import type { SharedRecord } from "$lib/api/types";
  import BrandMark from "$lib/components/BrandMark.svelte";
  import SharedPhoto from "$lib/components/sharing/SharedPhoto.svelte";
  import { recordTitle } from "$lib/recordTitle";
  import {
    openShare,
    sharedBookText,
    sharedText,
    shareSecret,
    shareUntil,
  } from "$lib/shareLinks";
  import { t } from "$lib/i18n";
  import { propertyName } from "$lib/i18n/builtInNames";

  let secret = $state<string | null>(null);
  let record = $state<SharedRecord | null>(null);
  let phase = $state<"loading" | "shown" | "ended" | "failed">("loading");
  let request: AbortController | null = null;

  const title = $derived(recordTitle(record?.title, record?.kind));
  const book = $derived(sharedBookText(record?.book ?? null));

  onMount(() => void open());
  onDestroy(() => request?.abort());

  async function open(): Promise<void> {
    request?.abort();
    const current = (request = new AbortController());
    secret = shareSecret(window.location.hash);
    record = null;
    if (!secret) {
      phase = "ended";
      return;
    }
    phase = "loading";
    try {
      record = await openShare(secret, current.signal);
      phase = "shown";
    } catch (error) {
      if (current.signal.aborted) return;
      phase =
        error instanceof ApiError && error.status === 404 ? "ended" : "failed";
    }
  }
</script>

<svelte:window onhashchange={() => void open()} />

<svelte:head>
  <title
    >{t("{title} — Pandary", {
      title: phase === "shown" ? title : t("Shared with you"),
    })}</title
  >
  <meta name="robots" content="noindex, nofollow" />
  <meta name="referrer" content="no-referrer" />
</svelte:head>

{#if phase === "shown" && record && secret}
  <main class="shared" class:with-photos={record.photo_count > 0}>
    {#if record.photo_count}
      <div class="photos">
        {#key secret}
          {#each { length: record.photo_count }, index (index)}
            <SharedPhoto
              {secret}
              number={index + 1}
              label={record.photo_count === 1
                ? title
                : t("{title}, photo {index, number} of {photoCount, number}", {
                    title,
                    index: index + 1,
                    photoCount: record.photo_count,
                  })}
            />
          {/each}
        {/key}
      </div>
    {/if}
    <article>
      <h1>{title}</h1>
      {#if book}<p class="book">{book}</p>{/if}
      {#if record.description}<p class="description">
          {record.description}
        </p>{/if}
      {#if record.properties.length}
        <dl>
          {#each record.properties as property, index (index)}
            <div>
              <dt>{propertyName(property.display_name)}</dt>
              <dd>{sharedText(property)}</dd>
            </div>
          {/each}
        </dl>
      {/if}
      <p class="ends">
        <BrandMark />
        <span
          >{t(
            "Shared from a Pandary catalogue. This link works until {expiresAt}.",
            { expiresAt: shareUntil(record.expires_at) },
          )}</span
        >
      </p>
    </article>
  </main>
{:else}
  <main class="message" aria-live="polite">
    <BrandMark />
    {#if phase === "loading"}
      <p role="status">
        <LoaderCircle class="spin" size={18} />
        {t("Opening…")}
      </p>
    {:else if phase === "ended"}
      <h1>{t("This link no longer works")}</h1>
      <p>
        {t(
          "It has expired, was stopped, or was not copied whole. Ask the person who sent it for a new one.",
        )}
      </p>
    {:else}
      <h1>{t("This could not be opened")}</h1>
      <p>
        {t("The link may still be good. Check the connection and try again.")}
      </p>
      <button class="button" type="button" onclick={() => void open()}
        >{t("Try again")}</button
      >
    {/if}
  </main>
{/if}

<style>
  .shared {
    display: grid;
    width: min(100%, 44rem);
    gap: 1.6rem;
    margin: 0 auto;
    padding: clamp(1rem, 4vw, 3rem) clamp(1rem, 4vw, 2rem) 3rem;
  }
  /* In one column the first photo leads, then the words, then the other photos. */
  .photos {
    display: contents;
  }
  .photos > :global(:first-child) {
    order: -1;
  }
  .photos > :global(:not(:first-child)) {
    order: 1;
  }
  article {
    min-width: 0;
  }
  h1 {
    margin: 0;
    overflow-wrap: anywhere;
    font-size: clamp(1.6rem, 4vw, 2.3rem);
    line-height: 1.12;
  }
  article > p {
    margin: 0.9rem 0 0;
    overflow-wrap: anywhere;
    line-height: 1.6;
  }
  .book {
    color: var(--muted);
  }
  .description {
    white-space: pre-line;
  }
  dl {
    margin: 1.6rem 0 0;
    border-top: 1px solid var(--line);
  }
  dl > div {
    display: grid;
    grid-template-columns: minmax(7rem, 2fr) minmax(0, 3fr);
    gap: 1rem;
    padding: 0.65rem 0;
    border-bottom: 1px solid var(--line);
  }
  dt {
    color: var(--muted);
  }
  dd {
    margin: 0;
    overflow-wrap: anywhere;
    white-space: pre-line;
  }
  article > .ends {
    display: flex;
    align-items: center;
    gap: 0.7rem;
    margin-top: 2rem;
    color: var(--muted);
    font-size: 0.82rem;
    line-height: 1.45;
  }
  .message {
    display: grid;
    width: min(100%, 32rem);
    min-height: 100dvh;
    margin: 0 auto;
    padding: 2rem 1.4rem;
    align-content: center;
    justify-items: start;
    gap: 1rem;
  }
  .message h1 {
    margin-top: 0.4rem;
  }
  .message p {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin: 0;
    color: var(--muted);
    line-height: 1.55;
  }
  @media (min-width: 900px) {
    .shared.with-photos {
      width: min(100%, 76rem);
      grid-template-columns: minmax(0, 7fr) minmax(19rem, 5fr);
      gap: clamp(2rem, 4vw, 3.5rem);
      align-items: start;
    }
    .photos {
      display: grid;
      gap: 0.8rem;
    }
    .with-photos article {
      position: sticky;
      top: 3rem;
    }
  }
</style>
