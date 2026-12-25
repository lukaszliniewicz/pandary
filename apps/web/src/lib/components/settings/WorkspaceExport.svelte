<script lang="ts">
  import Download from "@lucide/svelte/icons/download";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import PackageOpen from "@lucide/svelte/icons/package-open";
  import { onMount } from "svelte";
  import { resolve } from "$app/paths";
  import { api } from "$lib/api/client";
  import type { WorkspaceExportSummary } from "$lib/api/types";
  import { fileSize } from "$lib/fileSize";
  import Rich from "$lib/components/Rich.svelte";
  import { rich, t } from "$lib/i18n";

  let summary = $state<WorkspaceExportSummary | null>(null);
  let loading = $state(true);
  let error = $state("");
  let withFiles = $state(true);
  let started = $state(false);

  onMount(() => void load());

  async function load(): Promise<void> {
    loading = true;
    error = "";
    try {
      summary = await api<WorkspaceExportSummary>("/export/workspace/summary");
    } catch (reason) {
      error =
        reason instanceof Error
          ? reason.message
          : t("The size of the export could not be read.");
    } finally {
      loading = false;
    }
  }
</script>

<section class="card export-card" aria-labelledby="workspace-export-title">
  <header class="export-header">
    <span class="export-icon"><PackageOpen size={18} /></span>
    <div>
      <h2 id="workspace-export-title">{t("Take your catalogue with you")}</h2>
      <p class="muted small-copy">
        {t(
          "Download everything in this workspace as a ZIP file that other software can read. To recover or move a server, use its backup instead: Pandary cannot read this file back in yet.",
        )}
      </p>
    </div>
  </header>

  {#if loading}
    <p class="export-status" role="status">
      <LoaderCircle class="spin" size={16} />
      {t("Counting records and files…")}
    </p>
  {:else if error}
    <div class="form-error export-error" role="alert">
      <span>{error}</span>
      <button class="button small" type="button" onclick={() => void load()}
        >{t("Retry")}</button
      >
    </div>
  {:else if summary}
    <div class="export-body">
      <fieldset class="export-options">
        <legend
          >{#if summary.archived_records}{t(
              "{records, plural, one {# record, {archivedRecords, number} of them archived} other {# records, {archivedRecords, number} of them archived}}",
              {
                records: summary.records,
                archivedRecords: summary.archived_records,
              },
            )}{:else}{t("{records, plural, one {# record} other {# records}}", {
              records: summary.records,
            })}{/if}</legend
        >
        <label
          ><input
            type="radio"
            name="export-files"
            value={true}
            bind:group={withFiles}
          />
          <span
            ><b>{t("With original photos and recordings")}</b><small
              >{t(
                "{files, plural, one {# file, about {bytes}. Photos keep hidden details such as where they were taken.} other {# files, about {bytes}. Photos keep hidden details such as where they were taken.}}",
                {
                  files: summary.files,
                  bytes: fileSize(summary.file_bytes),
                },
              )}</small
            ></span
          ></label
        >
        <label
          ><input
            type="radio"
            name="export-files"
            value={false}
            bind:group={withFiles}
          />
          <span
            ><b>{t("Records, notes and text only")}</b><small
              >{t(
                "A small file that still lists every photo and recording.",
              )}</small
            ></span
          ></label
        >
      </fieldset>
      <p class="muted small-copy">
        {t(
          "Suggestions from AI that nobody has checked are marked as such. Deleted records, accounts, passwords and provider keys are left out.",
        )}
      </p>
      <div class="export-actions">
        <!-- A plain link, so the browser streams the file to disk itself. -->
        <a
          class="button primary"
          href={`/api/v1/export/workspace?files=${withFiles}`}
          rel="external"
          download
          onclick={() => (started = true)}
          ><Download size={16} /> {t("Download")}</a
        >
        <p class="muted small-copy" role="status">
          {#if started}{t(
              "Your browser is downloading the export. If it breaks off, start it again here.",
            )}{/if}
        </p>
      </div>
    </div>
  {/if}
  <p class="export-spreadsheet muted small-copy">
    <Rich
      parts={rich(
        "Only need a spreadsheet? Search or filter in <link>Find</link>, then choose Export CSV above the results.",
      )}
      >{#snippet link(text)}<a href={resolve("/catalogue")}>{text}</a
        >{/snippet}</Rich
    >
  </p>
</section>

<style>
  .export-header {
    display: flex;
    align-items: flex-start;
    gap: 0.75rem;
    padding: 1rem;
    border-bottom: 1px solid var(--line);
  }
  .export-header h2 {
    margin: 0 0 0.25rem;
  }
  .export-header p {
    max-width: 65ch;
    margin: 0;
  }
  .export-icon {
    display: grid;
    flex: 0 0 2.4rem;
    width: 2.4rem;
    height: 2.4rem;
    place-items: center;
    border-radius: 0.72rem;
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .export-status {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin: 0;
    padding: 1rem;
    color: var(--muted);
  }
  .export-error {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
    margin: 1rem;
  }
  .export-body {
    display: grid;
    gap: 1rem;
    padding: 1rem;
  }
  .export-body > p {
    max-width: 65ch;
    margin: 0;
  }
  .export-spreadsheet {
    margin: 0;
    padding: 0.85rem 1rem;
    border-top: 1px solid var(--line);
  }
  .export-options {
    display: grid;
    gap: 0.75rem;
    margin: 0;
    padding: 0;
    border: 0;
  }
  .export-options legend {
    margin-bottom: 0.65rem;
    padding: 0;
    font-weight: 690;
  }
  .export-options label {
    display: flex;
    align-items: flex-start;
    gap: 0.6rem;
    cursor: pointer;
  }
  .export-options input {
    flex: none;
    margin-top: 0.15rem;
  }
  .export-options b {
    display: block;
    font-weight: 650;
  }
  .export-options small {
    display: block;
    margin-top: 0.15rem;
    color: var(--muted);
    font-size: 0.8rem;
    line-height: 1.45;
  }
  .export-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.75rem;
  }
  .export-actions p {
    margin: 0;
  }
</style>
