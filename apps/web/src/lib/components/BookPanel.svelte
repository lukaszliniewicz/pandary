<script lang="ts">
  import BookCheck from "@lucide/svelte/icons/book-check";
  import BookOpen from "@lucide/svelte/icons/book-open";
  import Check from "@lucide/svelte/icons/check";
  import ExternalLink from "@lucide/svelte/icons/external-link";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Search from "@lucide/svelte/icons/search";
  import Save from "@lucide/svelte/icons/save";
  import IsbnField from "$lib/components/IsbnField.svelte";
  import { onMount } from "svelte";
  import { api, ApiError } from "$lib/api/client";
  import { PROVIDER_CALL_TIMEOUT_MS } from "$lib/api/timeouts";
  import { newUuid } from "$lib/browserCrypto";
  import type { NodeDetail } from "$lib/api/types";
  import { notify } from "$lib/stores/toasts";

  import {
    bookLookup,
    bookEvidenceLink,
    editionCreate,
    editionDraft,
    editionPatch,
  } from "$lib/bookMetadata";
  import type {
    Candidate,
    Edition,
    LookupResult,
    PendingBookAttachment,
  } from "$lib/bookMetadata";
  import { t } from "$lib/i18n";

  interface Props {
    node: NodeDetail;
    onchanged: () => void | Promise<void>;
  }

  const { node, onchanged }: Props = $props();
  let isbn = $state("");
  let title = $state("");
  let author = $state("");
  let candidates: Candidate[] = $state([]);
  let issues: Array<{ provider: string; detail: string; retryable: boolean }> =
    $state([]);
  let bookPolicies: Array<{
    id: string;
    display_name: string;
    revision: number;
  }> = $state([]);
  let policyId = $state("");
  let searching = $state(false);
  let busyIndex = $state(-1);
  let edition: Edition | null = $state(null);
  let loadingEdition = $state(false);
  let editing = $state(false);
  let editTitle = $state("");
  let editSubtitle = $state("");
  let publisher = $state("");
  let publicationDate = $state("");
  let pageCount = $state<number | undefined>();
  let physicalFormat = $state("");
  let series = $state("");
  let description = $state("");
  let subjects = $state("");
  let contributorText = $state("");
  let identifierText = $state("");
  let languages = $state("");
  let saving = $state(false);
  let refreshingCopy = $state(false);
  let pending = $state<PendingBookAttachment | null>(null);
  let disposed = false;

  const METADATA_STATES: Record<string, string> = {
    minimal: t("minimal"),
    enriched: t("enriched"),
    confirmed: t("confirmed"),
  };
  const CONTRIBUTOR_ROLES: Record<string, string> = {
    author: t("author"),
    translator: t("translator"),
    editor: t("editor"),
    illustrator: t("illustrator"),
    narrator: t("narrator"),
    contributor: t("contributor"),
  };
  function metadataStateLabel(state: string): string {
    return METADATA_STATES[state] ?? state;
  }
  function contributorRoleLabel(role: string): string {
    return CONTRIBUTOR_ROLES[role] ?? role.replaceAll("_", " ");
  }

  onMount(() => {
    title = node.provisional_name ?? "";
    if (node.book) void loadEdition(node.book.edition_id);
    void api<
      Array<{
        id: string;
        display_name: string;
        revision: number;
        lifecycle_state: string;
        grants: Array<{
          tool: { stable_name: string };
          execution_mode: string;
        }>;
      }>
    >("/tool-policies")
      .then((policies) => {
        if (disposed) return;
        bookPolicies = policies.filter(
          (policy) =>
            policy.lifecycle_state === "active" &&
            policy.grants.some(
              (grant) =>
                grant.tool.stable_name === "books.lookup" &&
                grant.execution_mode !== "denied",
            ),
        );
        policyId = bookPolicies[0]?.id ?? "";
      })
      .catch(() => undefined);
    return () => {
      disposed = true;
    };
  });

  function applyEdition(value: Edition): void {
    edition = value;
    const draft = editionDraft(value);
    editTitle = draft.title;
    editSubtitle = draft.subtitle;
    publisher = draft.publisher;
    publicationDate = draft.publicationDate;
    pageCount = draft.pageCount;
    physicalFormat = draft.physicalFormat;
    series = draft.series;
    description = draft.description;
    subjects = draft.subjects;
    contributorText = draft.contributors;
    identifierText = draft.identifiers;
    languages = draft.languages;
  }

  async function loadEdition(id: string): Promise<void> {
    loadingEdition = true;
    try {
      const value = await api<Edition>(`/books/editions/${id}`);
      if (!disposed) applyEdition(value);
    } catch (error) {
      if (!disposed)
        notify(
          error instanceof Error
            ? error.message
            : t("Could not load book metadata"),
          "danger",
        );
    } finally {
      if (!disposed) loadingEdition = false;
    }
  }

  async function lookup(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (searching || busyIndex !== -1 || pending || disposed) return;
    searching = true;
    try {
      const request = bookLookup(isbn, title, author);
      let result: LookupResult;
      if (policyId) {
        const toolRun = await api<{ normalized_result: typeof result }>(
          "/tool-runs/execute",
          {
            method: "POST",
            timeoutMs: PROVIDER_CALL_TIMEOUT_MS,
            json: {
              policy_id: policyId,
              tool_name: "books.lookup",
              arguments: request.arguments,
              idempotency_key: `book-ui:${newUuid()}`,
              execution_context: "explicit_request",
            },
          },
        );
        result = toolRun.normalized_result;
      } else {
        result = await api<LookupResult>(`/books/lookup?${request.query}`);
      }
      if (disposed) return;
      candidates = result.candidates;
      issues = result.issues;
      if (!result.candidates.length)
        notify(
          t(
            "No catalogue candidates matched. You can still enter metadata manually.",
          ),
          "warning",
        );
    } catch (error) {
      if (!disposed)
        notify(
          error instanceof Error ? error.message : t("Book lookup failed"),
          "danger",
        );
    } finally {
      if (!disposed) searching = false;
    }
  }

  async function useCandidate(
    candidate: Candidate,
    index: number,
  ): Promise<void> {
    if (
      disposed ||
      searching ||
      refreshingCopy ||
      busyIndex !== -1 ||
      (pending && pending.candidate !== candidate)
    )
      return;
    const target = {
      id: node.id,
      version: Math.max(node.version, pending?.nodeVersion ?? node.version),
    };
    const changed = onchanged;
    if (pending && pending.nodeId !== target.id) return;
    const retry = pending !== null;
    const attachment = pending ?? {
      candidate,
      id: newUuid(),
      edition: null,
      nodeId: target.id,
      nodeVersion: target.version,
      copyName: node.provisional_name ?? t("Untitled copy"),
    };
    pending = attachment;
    busyIndex = index;
    try {
      let created = attachment.edition;
      // A lost create response is reconciled using the original caller-supplied ID.
      if (!created && retry) {
        try {
          created = await api<Edition>(`/books/editions/${attachment.id}`);
        } catch (error) {
          if (!(error instanceof ApiError && error.status === 404)) throw error;
        }
      }
      if (!created)
        created = await api<Edition>("/books/editions", {
          method: "POST",
          json: editionCreate(candidate, attachment.id),
        });
      attachment.edition = created;
      if (disposed) return;
      pending = { ...attachment };
      await api(`/nodes/${target.id}/book-binding`, {
        method: "POST",
        json: { edition_id: created.id, expected_node_version: target.version },
      });
      if (disposed) return;
      applyEdition(created);
      candidates = [];
      pending = null;
      notify(t("Edition metadata attached to this physical copy."), "positive");
      await changed();
    } catch (error) {
      if (disposed) return;
      if (
        !attachment.edition &&
        error instanceof ApiError &&
        [400, 422].includes(error.status)
      )
        pending = null;
      if (!disposed)
        notify(
          error instanceof Error
            ? error.message
            : t("Could not attach this edition"),
          "danger",
        );
    } finally {
      if (!disposed) busyIndex = -1;
    }
  }

  async function refreshCopy(): Promise<void> {
    if (!pending || disposed || refreshingCopy || busyIndex !== -1) return;
    const attachment = pending;
    const changed = onchanged;
    refreshingCopy = true;
    try {
      const fresh = await api<NodeDetail>(`/nodes/${attachment.nodeId}`);
      if (disposed) return;
      if (fresh.book?.edition_id === attachment.id && attachment.edition) {
        applyEdition(attachment.edition);
        pending = null;
        candidates = [];
        notify(
          t("This copy is already attached to the selected edition."),
          "positive",
        );
        await changed();
      } else {
        pending = {
          ...attachment,
          nodeVersion: fresh.version,
          copyName: fresh.provisional_name ?? t("Untitled copy"),
        };
        notify(
          t("Copy refreshed. Review it before retrying attachment."),
          "warning",
        );
      }
    } catch (error) {
      if (!disposed)
        notify(
          error instanceof Error
            ? error.message
            : t("Could not refresh this copy"),
          "danger",
        );
    } finally {
      if (!disposed) refreshingCopy = false;
    }
  }

  async function saveEdition(): Promise<void> {
    if (!edition || saving || disposed) return;
    const editionId = edition.id;
    const changed = onchanged;
    let patch: ReturnType<typeof editionPatch>;
    try {
      patch = editionPatch(
        edition.version,
        {
          title: editTitle,
          subtitle: editSubtitle,
          publisher,
          publicationDate,
          pageCount,
          physicalFormat,
          series,
          description,
          subjects,
          contributors: contributorText,
          identifiers: identifierText,
          languages,
        },
        edition,
      );
    } catch (error) {
      notify(
        error instanceof Error ? error.message : t("Check the book details."),
        "danger",
      );
      return;
    }
    saving = true;
    try {
      const saved = await api<Edition>(`/books/editions/${editionId}`, {
        method: "PATCH",
        json: patch,
      });
      if (disposed) return;
      applyEdition(saved);
      editing = false;
      notify(t("Book metadata updated for every bound copy."), "positive");
      await changed();
    } catch (error) {
      if (disposed) return;
      if (error instanceof ApiError && error.status === 409) {
        await loadEdition(editionId);
        if (disposed) return;
        editing = true;
      }
      notify(
        error instanceof Error
          ? error.message
          : t("Could not update book metadata"),
        "danger",
      );
    } finally {
      if (!disposed) saving = false;
    }
  }
</script>

{#if loadingEdition}
  <section class="card book-loading">
    <LoaderCircle class="spin" size={22} />
    {t("Loading edition metadata…")}
  </section>
{:else if edition}
  <section class="card edition-card">
    <div class="card-header">
      <div>
        <p class="eyebrow">{t("Bound edition")}</p>
        <h2>{edition.title || edition.work_title || t("Untitled book")}</h2>
        <p class="muted small-copy">
          {t(
            "Shared bibliographic data; this physical copy keeps its own place and label.",
          )}
        </p>
      </div>
      <span class="status-pill positive"
        ><BookCheck size={14} />
        {metadataStateLabel(edition.metadata_state)}</span
      >
    </div>
    {#if editing}
      <div class="edition-form">
        <div class="two-column">
          <label class="field"
            ><span>{t("Title")}</span><input
              class="input"
              disabled={saving}
              bind:value={editTitle}
            /></label
          ><label class="field"
            ><span>{t("Subtitle")}</span><input
              class="input"
              disabled={saving}
              bind:value={editSubtitle}
            /></label
          >
        </div>
        <div class="three-column">
          <label class="field"
            ><span>{t("Publisher")}</span><input
              class="input"
              disabled={saving}
              bind:value={publisher}
            /></label
          ><label class="field"
            ><span>{t("Publication year / date")}</span><input
              class="input"
              disabled={saving}
              bind:value={publicationDate}
              placeholder={t("1998, or a more precise date")}
            /></label
          ><label class="field"
            ><span>{t("Page count")}</span><input
              class="input"
              disabled={saving}
              bind:value={pageCount}
              type="number"
              min="1"
            /></label
          >
        </div>
        <div class="two-column">
          <label class="field"
            ><span>{t("Format")}</span><input
              class="input"
              disabled={saving}
              bind:value={physicalFormat}
              placeholder={t("Hardcover, paperback…")}
            /></label
          ><label class="field"
            ><span>{t("Series")}</span><input
              class="input"
              disabled={saving}
              bind:value={series}
            /></label
          >
        </div>
        <label class="field"
          ><span>{t("Subjects")} <small>{t("comma-separated")}</small></span
          ><input
            class="input"
            disabled={saving}
            bind:value={subjects}
          /></label
        >
        <div class="two-column">
          <label class="field"
            ><span
              >{t("Contributors")}
              <small>{t("one per line: role | name")}</small></span
            ><textarea
              class="textarea"
              rows="4"
              disabled={saving}
              bind:value={contributorText}
              placeholder={t("author | Jane Doe\ntranslator | John Smith")}
            ></textarea></label
          >
          <label class="field"
            ><span
              >{t("Identifiers")}
              <small>{t("one per line: scheme | value")}</small></span
            ><textarea
              class="textarea"
              rows="4"
              disabled={saving}
              bind:value={identifierText}
              placeholder={t("isbn_13 | 978…\nisbn_10 | …")}></textarea></label
          >
        </div>
        <label class="field"
          ><span>{t("Languages")} <small>{t("comma-separated")}</small></span
          ><input
            class="input"
            disabled={saving}
            bind:value={languages}
            placeholder={t("en, pl")}
          /></label
        >
        <label class="field"
          ><span>{t("Description")}</span><textarea
            class="textarea"
            disabled={saving}
            bind:value={description}></textarea></label
        >
        <div class="form-actions">
          <button
            class="button ghost"
            type="button"
            disabled={saving}
            onclick={() => (editing = false)}>{t("Cancel")}</button
          ><button
            class="button primary"
            type="button"
            disabled={saving}
            onclick={saveEdition}><Save size={16} /> {t("Save edition")}</button
          >
        </div>
      </div>
    {:else}
      <div class="edition-detail">
        <dl>
          <div>
            <dt>{t("Contributors")}</dt>
            <dd>
              {edition.contributors
                .map((person) =>
                  t("{person} ({role})", {
                    person: person.name,
                    role: contributorRoleLabel(person.role),
                  }),
                )
                .join(", ") || "—"}
            </dd>
          </div>
          <div>
            <dt>{t("Publisher")}</dt>
            <dd>{edition.publisher || "—"}</dd>
          </div>
          <div>
            <dt>{t("Publication")}</dt>
            <dd>{edition.publication_date_text || "—"}</dd>
          </div>
          <div>
            <dt>{t("Format")}</dt>
            <dd>
              {[
                edition.physical_format,
                edition.page_count
                  ? t("{count, plural, one {# page} other {# pages}}", {
                      count: edition.page_count,
                    })
                  : null,
              ]
                .filter(Boolean)
                .join(" · ") || "—"}
            </dd>
          </div>
          <div>
            <dt>{t("Identifiers")}</dt>
            <dd>
              {edition.identifiers
                .map(
                  (identifier) =>
                    `${identifier.scheme.replaceAll("_", " ").toUpperCase()} ${identifier.value}`,
                )
                .join(" · ") || "—"}
            </dd>
          </div>
          <div>
            <dt>{t("Languages")}</dt>
            <dd>{edition.languages.map(String).join(", ") || "—"}</dd>
          </div>
        </dl>
        {#if edition.description}<p class="book-description">
            {edition.description}
          </p>{/if}
        {#if edition.subjects.length}<div class="chip-row">
            {#each edition.subjects.slice(0, 16) as subject, subjectIndex (subjectIndex)}<span
                class="chip">{String(subject)}</span
              >{/each}
          </div>{/if}
        <button class="button" type="button" onclick={() => (editing = true)}
          >{t("Edit bibliographic metadata")}</button
        >
      </div>
    {/if}
  </section>
{:else}
  <section class="card lookup-card">
    <div class="card-header">
      <div>
        <h2>{t("Identify this edition")}</h2>
        <p class="muted small-copy">
          {t(
            "Search structured catalogues first. Keep source attribution and compare candidates before binding.",
          )}
        </p>
      </div>
      <BookOpen size={19} class="muted" />
    </div>
    <form class="lookup-form" onsubmit={lookup}>
      <IsbnField id="book-lookup-isbn" label={t("ISBN")} bind:value={isbn} />
      <span class="or">{t("or")}</span><label class="field title-field"
        ><span>{t("Title")}</span><input
          class="input"
          bind:value={title}
          required={!isbn.trim()}
        /></label
      ><label class="field"
        ><span>{t("Author")} <small>{t("optional")}</small></span><input
          class="input"
          bind:value={author}
        /></label
      ><button
        class="button primary"
        type="submit"
        disabled={searching ||
          refreshingCopy ||
          busyIndex !== -1 ||
          pending !== null}
        >{#if searching}<LoaderCircle class="spin" size={16} />{:else}<Search
            size={16}
          />{/if}
        {t("Look up")}</button
      >{#if bookPolicies.length}<label class="field policy-field"
          ><span>{t("Research policy")}</span><select
            class="select"
            bind:value={policyId}
            >{#each bookPolicies as policy (policy.id)}<option value={policy.id}
                >{t("{name} v{revision}", {
                  name: policy.display_name,
                  revision: policy.revision,
                })}</option
              >{/each}</select
          ></label
        >{/if}
    </form>
    {#if issues.length}<div class="provider-issues">
        {#each issues as issue, issueIndex (issueIndex)}<p>
            <strong>{issue.provider.replaceAll("_", " ")}</strong>
            {issue.detail}
          </p>{/each}
      </div>{/if}
    {#if pending}
      <div class="provider-issues" role="status">
        <p>
          {t(
            "Attachment is unfinished. Retry this candidate to reuse the same edition.",
          )}
        </p>
        <p>
          {t(
            "Copy: {copyName} · version {nodeVersion}. Refresh and review it if it changed.",
            { copyName: pending.copyName, nodeVersion: pending.nodeVersion },
          )}
        </p>
        <button
          class="button small"
          type="button"
          disabled={refreshingCopy || busyIndex !== -1}
          onclick={refreshCopy}>{t("Refresh copy")}</button
        >
      </div>
    {/if}
    {#if candidates.length}<div class="candidate-list">
        {#each candidates as candidate, index (`${candidate.evidence.source}:${candidate.evidence.source_record_id}`)}{@const sourceLink =
            bookEvidenceLink(candidate.evidence.source_url)}
          <article class="candidate">
            <span class="candidate-cover"
              >{#if candidate.cover_url}<img
                  src={candidate.cover_url}
                  alt=""
                  referrerpolicy="no-referrer"
                />{:else}<BookOpen size={22} />{/if}</span
            >
            <div>
              <div class="candidate-title">
                <strong>{candidate.title}</strong><span class="status-pill"
                  >{t("{score}% match", {
                    score: Math.round(candidate.match_score * 100),
                  })}</span
                >
              </div>
              {#if candidate.subtitle}<p>{candidate.subtitle}</p>{/if}<small
                >{candidate.contributors
                  .map((person) => person.name)
                  .join(", ") || t("Unknown contributor")} · {candidate.publisher ||
                  t("Unknown publisher")} · {candidate.publication_date?.raw ||
                  t("Unknown date")}</small
              ><span class="identifier-line"
                >{candidate.identifiers
                  .map((identifier) => identifier.value)
                  .join(" · ")}</span
              ><span class="source-line"
                >{t("Source: {source}", {
                  source: candidate.evidence.source.replaceAll("_", " "),
                })}{#if sourceLink}<a
                    href={sourceLink.protocol === "https:"
                      ? `https:${sourceLink.target}`
                      : `http:${sourceLink.target}`}
                    target="_blank"
                    rel="noreferrer"
                    >{t("Evidence")} <ExternalLink size={12} /></a
                  >{/if}</span
              >
            </div>
            <button
              class="button small primary"
              type="button"
              disabled={searching ||
                refreshingCopy ||
                busyIndex !== -1 ||
                (pending !== null && pending.candidate !== candidate)}
              onclick={() => useCandidate(candidate, index)}
              >{#if busyIndex === index}<LoaderCircle
                  class="spin"
                  size={14}
                />{:else}<Check size={14} />{/if}
              {pending?.candidate === candidate
                ? t("Retry attachment")
                : t("Use edition")}</button
            >
          </article>{/each}
      </div>{/if}
  </section>
{/if}

<style>
  .book-loading {
    display: flex;
    min-height: 15rem;
    align-items: center;
    justify-content: center;
    gap: 0.6rem;
    color: var(--muted);
  }
  .lookup-form {
    display: grid;
    grid-template-columns:
      minmax(14rem, 0.7fr) auto minmax(12rem, 1fr) minmax(10rem, 0.65fr)
      auto;
    align-items: end;
    gap: 0.6rem;
    padding: 1rem;
  }
  .or {
    align-self: center;
    margin-top: 1.2rem;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .policy-field {
    grid-column: 1 / -1;
  }
  .provider-issues {
    padding: 0.7rem 1rem;
    border-block: 1px solid var(--line);
    background: var(--warning-wash);
    color: var(--warning);
  }
  .provider-issues p {
    margin: 0.15rem 0;
    font-size: 0.7rem;
  }
  .candidate {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr) auto;
    align-items: center;
    gap: 0.8rem;
    padding: 0.8rem 1rem;
    border-top: 1px solid var(--line);
  }
  .candidate-cover {
    display: grid;
    width: 3.5rem;
    height: 4.7rem;
    place-items: center;
    overflow: hidden;
    border-radius: 0.4rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .candidate-cover img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .candidate > div {
    display: grid;
    min-width: 0;
  }
  .candidate-title {
    display: flex;
    align-items: center;
    gap: 0.5rem;
  }
  .candidate-title .status-pill {
    margin-left: auto;
  }
  .candidate p {
    margin: 0.05rem 0;
    color: var(--muted);
    font-size: 0.75rem;
  }
  .candidate small,
  .identifier-line,
  .source-line {
    color: var(--muted);
    font-size: 0.65rem;
  }
  .source-line {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin-top: 0.2rem;
  }
  .source-line a {
    display: inline-flex;
    align-items: center;
    gap: 0.2rem;
    color: var(--accent-ink);
  }
  .edition-form,
  .edition-detail {
    display: grid;
    gap: 0.8rem;
    padding: 1rem;
  }
  .form-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.5rem;
  }
  .edition-detail dl {
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 0.6rem;
    margin: 0;
  }
  .edition-detail dl div {
    display: grid;
    padding: 0.7rem;
    border: 1px solid var(--line);
    border-radius: 0.6rem;
    background: var(--raised);
  }
  .edition-detail dt {
    color: var(--muted);
    font-size: 0.66rem;
  }
  .edition-detail dd {
    margin: 0;
    overflow-wrap: anywhere;
    font-size: 0.78rem;
  }
  .book-description {
    margin: 0;
    color: var(--muted);
  }
  .edition-detail > .button {
    justify-self: start;
  }
  @media (max-width: 850px) {
    .lookup-form {
      grid-template-columns: 1fr 1fr;
    }
    .or {
      display: none;
    }
    .lookup-form .button {
      grid-column: 1 / -1;
    }
  }
  @media (max-width: 600px) {
    .lookup-form {
      grid-template-columns: 1fr;
    }
    .candidate {
      grid-template-columns: auto 1fr;
    }
    .candidate > .button {
      grid-column: 2;
      justify-self: start;
    }
    .candidate-title {
      align-items: flex-start;
      flex-direction: column;
    }
    .candidate-title .status-pill {
      margin: 0;
    }
    .edition-detail dl {
      grid-template-columns: 1fr;
    }
  }
</style>
