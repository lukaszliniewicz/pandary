<!-- Choose what a link shows, then copy it. Nothing goes out that is not ticked. -->
<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import Copy from "@lucide/svelte/icons/copy";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import { onMount, tick } from "svelte";
  import { api, mediaUrl } from "$lib/api/client";
  import type {
    ShareLinkCreate,
    ShareLinkCreated,
    ShareOptions,
  } from "$lib/api/types";
  import Dialog from "$lib/components/Dialog.svelte";
  import LoadError, { failureReason } from "$lib/components/LoadError.svelte";
  import { recordTitle } from "$lib/recordTitle";
  import { sharedBookText, sharedText, shareUntil } from "$lib/shareLinks";
  import { guardUnsavedChanges } from "$lib/unsavedChanges";
  import { t } from "$lib/i18n";
  import { kindName, propertyName } from "$lib/i18n/builtInNames";

  interface Props {
    recordId: string;
    onclose: () => void;
    /** A link was made, or may have been: the answer to a request can get lost. */
    onshared: () => void;
  }

  const { recordId, onclose, onshared }: Props = $props();
  const uid = $props.id();
  const durations: { days: ShareLinkCreate["days"]; label: string }[] = [
    { days: 1, label: t("1 day") },
    { days: 7, label: t("1 week") },
    { days: 30, label: t("1 month") },
    { days: 90, label: t("3 months") },
  ];

  let options = $state<ShareOptions | null>(null);
  let loadProblem = $state("");
  let problem = $state("");
  let description = $state(false);
  let book = $state(false);
  let photos = $state<string[]>([]);
  let properties = $state<string[]>([]);
  let days = $state<ShareLinkCreate["days"]>(7);
  let saving = $state(false);
  let created = $state<ShareLinkCreated | null>(null);
  let copied = $state<"" | "copied" | "failed">("");
  let address = $state<HTMLInputElement>();

  const plain = $derived(
    options?.properties.filter((item) => item.suggested) ?? [],
  );
  const others = $derived(
    options?.properties.filter((item) => !item.suggested) ?? [],
  );
  const heading = $derived(
    options
      ? t("Share “{title}”", {
          title: recordTitle(options.title, kindName(options.kind)),
        })
      : t("Share"),
  );

  onMount(() => void load());
  guardUnsavedChanges(
    () => created !== null && copied !== "copied",
    t("If you leave now, the link will be lost: it was not copied yet."),
  );

  async function load(): Promise<void> {
    loadProblem = "";
    try {
      const read = await api<ShareOptions>(
        `/nodes/${encodeURIComponent(recordId)}/share-options`,
      );
      options = read;
      description = read.description !== null;
      book = read.book !== null;
      photos = read.photos.filter((it) => it.suggested).map((it) => it.id);
      properties = read.properties
        .filter((it) => it.suggested)
        .map((it) => it.key);
    } catch (error) {
      loadProblem = failureReason(error);
    }
  }

  async function share(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    // Enter in the finished link's field also submits the form.
    if (saving || !options || created) return;
    saving = true;
    problem = "";
    try {
      created = await api<ShareLinkCreated>(
        `/nodes/${encodeURIComponent(recordId)}/share-links`,
        {
          method: "POST",
          json: {
            description,
            book,
            photo_ids: photos,
            property_keys: properties,
            days,
          } satisfies ShareLinkCreate,
        },
      );
      await tick();
      address?.focus();
      address?.select();
    } catch (error) {
      problem = failureReason(error);
    } finally {
      saving = false;
      onshared();
    }
  }

  /** The link is shown once, so a stray click or Escape must not take it away. */
  function dismiss(): void {
    if (!created || copied === "copied") onclose();
  }

  async function copy(): Promise<void> {
    if (!created) return;
    try {
      await navigator.clipboard.writeText(created.url);
      copied = "copied";
    } catch {
      copied = "failed";
      address?.select();
    }
  }
</script>

{#snippet choices(items: ShareOptions["properties"])}
  {#each items as item (item.key)}
    <label class="choice">
      <input
        type="checkbox"
        value={item.key}
        bind:group={properties}
        disabled={saving}
      />
      <span><b>{propertyName(item.display_name)}</b> {sharedText(item)}</span>
    </label>
  {/each}
{/snippet}

<Dialog labelledby={`${uid}-title`} align="top" busy={saving} onclose={dismiss}>
  <form class="share-dialog card" onsubmit={share}>
    <header>
      <h2 id={`${uid}-title`}>{heading}</h2>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close")}
        disabled={saving}
        onclick={onclose}><X size={18} /></button
      >
    </header>

    {#if created}
      <p>
        {t(
          "The link works until {expiresAt}. Copy it now: it is shown only this once.",
          { expiresAt: shareUntil(created.link.expires_at) },
        )}
      </p>
      <div class="address">
        <input
          bind:this={address}
          class="input"
          readonly
          aria-label={t("Link")}
          value={created.url}
          onfocus={(event) => event.currentTarget.select()}
          oncopy={() => (copied = "copied")}
        />
        <button class="button primary" type="button" onclick={() => void copy()}
          >{#if copied === "copied"}<Check size={16} />
            {t("Copied")}{:else}<Copy size={16} /> {t("Copy")}{/if}</button
        >
      </div>
      <p class="quiet" role="status">
        {copied === "failed"
          ? t(
              "The browser did not allow copying. Select the link and copy it yourself.",
            )
          : t("You can stop it at any time on the record or in Settings.")}
      </p>
      <footer>
        <button class="button" type="button" onclick={onclose}
          >{t("Done")}</button
        >
      </footer>
    {:else if loadProblem}
      <LoadError
        message={t("Could not load what can be shared.")}
        reason={loadProblem}
        onretry={() => void load()}
      />
    {:else if !options}
      <p class="quiet" role="status">
        <LoaderCircle class="spin" size={16} />
        {t("Reading the record…")}
      </p>
    {:else}
      <p>
        {t(
          "Anybody who has the link sees the name and what you tick here, without an account.",
        )}
      </p>

      {#if options.photos.length}
        <fieldset disabled={saving}>
          <legend>
            {t("Photos")}
            {#if options.photos.length > 1}
              <button
                class="button ghost small"
                type="button"
                onclick={() =>
                  (photos =
                    photos.length === options?.photos.length
                      ? []
                      : (options?.photos.map((it) => it.id) ?? []))}
                >{photos.length === options.photos.length
                  ? t("Untick all")
                  : t("Tick all")}</button
              >
            {/if}
          </legend>
          <div class="photos">
            {#each options.photos as photo, index (photo.id)}
              <label class:ticked={photos.includes(photo.id)}>
                <img
                  src={mediaUrl(photo.id, "thumbnail")}
                  alt=""
                  loading="lazy"
                />
                <input
                  type="checkbox"
                  value={photo.id}
                  bind:group={photos}
                  aria-label={t("Photo {index}", { index: index + 1 })}
                />
              </label>
            {/each}
          </div>
          <p class="quiet">
            {t("The place and time a photo was taken stay here.")}
          </p>
        </fieldset>
      {/if}

      {#if options.description !== null || options.book || plain.length}
        <fieldset disabled={saving}>
          <legend>{t("Details")}</legend>
          {#if options.description !== null}
            <label class="choice">
              <input type="checkbox" bind:checked={description} />
              <span class="whole"
                ><b>{t("Description")}</b> {options.description}</span
              >
            </label>
          {/if}
          {#if options.book}
            <label class="choice">
              <input type="checkbox" bind:checked={book} />
              <span
                ><b>{t("Book")}</b>
                {sharedBookText(options.book) || t("Its details")}</span
              >
            </label>
          {/if}
          {@render choices(plain)}
        </fieldset>
      {/if}

      {#if others.length}
        <fieldset disabled={saving}>
          <legend>{t("Private unless you tick it")}</legend>
          {@render choices(others)}
        </fieldset>
      {/if}

      <fieldset disabled={saving}>
        <legend>{t("Works for")}</legend>
        <div class="durations">
          {#each durations as duration (duration.days)}
            <label
              ><input
                type="radio"
                name={`${uid}-days`}
                value={duration.days}
                bind:group={days}
              />
              {duration.label}</label
            >
          {/each}
        </div>
      </fieldset>

      {#if problem}<p class="problem" role="alert">{problem}</p>{/if}
      <footer>
        <button
          class="button ghost"
          type="button"
          disabled={saving}
          onclick={onclose}>{t("Cancel")}</button
        >
        <button class="button primary" type="submit" disabled={saving}
          >{#if saving}<LoaderCircle class="spin" size={16} />{/if}
          {t("Make link")}</button
        >
      </footer>
    {/if}
  </form>
</Dialog>

<style>
  .share-dialog {
    display: grid;
    width: min(34rem, calc(100vw - 2rem));
    gap: 1.1rem;
    padding: 1.2rem;
  }
  header,
  footer,
  .address {
    display: flex;
    align-items: center;
    gap: 0.6rem;
  }
  header {
    justify-content: space-between;
  }
  footer {
    justify-content: flex-end;
  }
  h2 {
    margin: 0;
    overflow-wrap: anywhere;
    font-size: 1.1rem;
  }
  p {
    margin: 0;
  }
  .quiet {
    color: var(--muted);
    font-size: 0.82rem;
  }
  .problem {
    color: var(--danger);
  }
  fieldset {
    display: grid;
    min-width: 0;
    gap: 0.55rem;
    margin: 0;
    padding: 0;
    border: 0;
  }
  legend {
    display: flex;
    width: 100%;
    min-height: 2rem;
    align-items: center;
    justify-content: space-between;
    padding: 0;
    font-weight: 650;
  }
  .photos {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(5.4rem, 1fr));
    gap: 0.5rem;
  }
  .photos label {
    position: relative;
    display: block;
    border-radius: 0.6rem;
    cursor: pointer;
  }
  .photos img {
    display: block;
    width: 100%;
    aspect-ratio: 1;
    border-radius: 0.6rem;
    background: var(--paper);
    object-fit: cover;
    opacity: 0.55;
  }
  .photos .ticked img {
    outline: 2px solid var(--accent-action);
    opacity: 1;
  }
  .photos input {
    position: absolute;
    top: 0.4rem;
    left: 0.4rem;
  }
  .choice {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr);
    gap: 0.6rem;
    cursor: pointer;
    line-height: 1.4;
  }
  .choice input {
    margin-top: 0.15rem;
  }
  .choice span {
    overflow-wrap: anywhere;
    color: var(--muted);
  }
  .choice b {
    margin-right: 0.3rem;
    color: var(--ink);
    font-weight: 600;
  }
  .whole {
    white-space: pre-line;
  }
  .durations {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem 1.2rem;
  }
  .durations label {
    display: inline-flex;
    align-items: center;
    gap: 0.45rem;
    cursor: pointer;
  }
  .address .input {
    min-width: 0;
    flex: 1;
  }
</style>
