<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import FileUp from "@lucide/svelte/icons/file-up";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import { resolve } from "$app/paths";
  import { api, ApiError } from "$lib/api/client";
  import { referenceData } from "$lib/api/referenceData";
  import type { AttributeDefinition } from "$lib/api/types";
  import {
    importTag,
    importTargets,
    reportFromRefusal,
    type RecordsImportInspection,
    type RecordsImportOptions,
    type RecordsImportReport,
  } from "$lib/recordsImport";
  import { t } from "$lib/i18n";

  let definitions = $state<AttributeDefinition[]>([]);
  let definitionsMissing = $state(false);
  const definitionsLoaded = referenceData<AttributeDefinition[]>(
    "/metadata/attribute-definitions",
  )
    .then((value) => void (definitions = value))
    .catch(() => void (definitionsMissing = true));
  let file = $state.raw<File | null>(null);
  let inspection = $state<RecordsImportInspection | null>(null);
  let report = $state<RecordsImportReport | null>(null);
  let busy = $state<"" | "inspect" | "check" | "import">("");
  let error = $state("");
  let encodingGuessed = $state(false);
  let input: HTMLInputElement | undefined = $state();

  let createPlaces = $state(true);
  let createCategories = $state(false);
  let createCollections = $state(false);
  let suggestedTag = importTag();
  let tag = $state(suggestedTag);

  const targets = $derived(importTargets(definitions));
  const taken = $derived(
    new Set(inspection?.columns.map(({ target }) => target).filter(Boolean)),
  );
  // A column can be wrong without any row failing, so look at the errors too.
  const blocked = $derived(
    report !== null &&
      (report.failed > 0 ||
        report.issues.some(({ level }) => level === "error")),
  );
  const importable = $derived(
    report !== null && !report.applied && !blocked && report.created > 0,
  );
  const newThings = $derived(
    report
      ? [
          { label: t("New places"), names: report.new_places },
          { label: t("New categories"), names: report.new_categories },
          { label: t("New collections"), names: report.new_collections },
          { label: t("New tags"), names: report.new_tags },
        ].filter(({ names }) => names.length > 0)
      : [],
  );

  function reason(value: unknown, fallback: string): string {
    return value instanceof Error ? value.message : fallback;
  }

  async function inspect(
    chosen: File,
    format?: { encoding: string; delimiter: string },
  ): Promise<void> {
    const before = inspection?.encoding;
    busy = "inspect";
    error = "";
    report = null;
    const body = new FormData();
    body.set("file", chosen);
    if (format) body.set("options", JSON.stringify(format));
    try {
      const found = await api<RecordsImportInspection>(
        "/import/records/inspect",
        { method: "POST", body },
      );
      await definitionsLoaded;
      // Send only what the lists below can show.
      const known = new Set(
        targets.flatMap((group) => group.targets.map(({ value }) => value)),
      );
      for (const column of found.columns)
        if (column.target && !known.has(column.target)) column.target = null;
      inspection = found;
      file = chosen;
      if (!format) {
        encodingGuessed = found.encoding.startsWith("windows-");
        // Keep a tag somebody typed; a corrected file is still the same import.
        if (tag === suggestedTag) suggestTag();
      } else if (format.encoding !== before) encodingGuessed = false;
    } catch (failure) {
      error = reason(failure, t("The file could not be read."));
    } finally {
      busy = "";
    }
  }

  async function run(dryRun: boolean): Promise<void> {
    if (!file || !inspection || busy) return;
    busy = dryRun ? "check" : "import";
    error = "";
    const options: RecordsImportOptions = {
      encoding: inspection.encoding,
      delimiter: inspection.delimiter,
      decimal_comma: inspection.decimal_comma,
      columns: Object.fromEntries(
        inspection.columns
          .filter(({ target }) => target)
          .map(({ index, target }) => [index, target!]),
      ),
      create_places: createPlaces,
      create_categories: createCategories,
      create_collections: createCollections,
      tag_all: tag.trim() || null,
    };
    const body = new FormData();
    body.set("file", file);
    body.set("options", JSON.stringify(options));
    try {
      report = await api<RecordsImportReport>(
        `/import/records?dry_run=${dryRun}`,
        { method: "POST", body },
      );
    } catch (failure) {
      const refused =
        failure instanceof ApiError ? reportFromRefusal(failure.detail) : null;
      if (refused) report = refused;
      else
        error = dryRun
          ? reason(failure, t("The list could not be checked."))
          : `${reason(failure, t("The list could not be imported."))} ${t(
              "You can safely try again: records that are already here are left alone.",
            )}`;
    } finally {
      busy = "";
    }
  }

  /** Read the file again in another way; if that fails, show the way still in use. */
  async function reread(
    select: HTMLSelectElement,
    field: "encoding" | "delimiter",
  ): Promise<void> {
    if (!file || !inspection) return;
    const { encoding, delimiter } = inspection;
    await inspect(file, { encoding, delimiter, [field]: select.value });
    select.value = inspection[field];
  }

  function changed(): void {
    // A report describes the choices it was made with.
    report = null;
  }

  function suggestTag(): void {
    suggestedTag = importTag();
    tag = suggestedTag;
  }

  function again(): void {
    suggestTag();
    file = null;
    inspection = null;
    report = null;
    error = "";
  }
</script>

<section class="card import-card" aria-labelledby="records-import-title">
  <header>
    <span class="import-icon"><FileUp size={18} /></span>
    <div>
      <h2 id="records-import-title">{t("Bring in a list")}</h2>
      <p class="muted small-copy">
        {t(
          "Turn a CSV file from a spreadsheet or another app into records, up to 2,000 rows at a time. You see what will happen before anything is saved, and records you already have are never changed.",
        )}
      </p>
    </div>
  </header>

  <div class="import-body">
    {#if error}<p class="form-error" role="alert">{error}</p>{/if}
    {#if definitionsMissing}<p class="form-error" role="alert">
        {t(
          "Your properties could not be loaded, so columns cannot be matched to them. Reload the page to try again.",
        )}
      </p>{/if}

    {#if report?.applied}
      <div class="import-done" role="status">
        <span class="done-icon"><Check size={18} /></span>
        <div>
          <strong
            >{t(
              "{created, plural, one {# record imported} other {# records imported}}",
              { created: report.created },
            )}</strong
          >
          <p class="muted small-copy">
            {#if tag.trim()}{t(
                "They appear in search within a few minutes. Each one has the tag “{tag}”, so you can find them together.",
                { tag: tag.trim() },
              )}{:else}{t("They appear in search within a few minutes.")}{/if}
          </p>
        </div>
      </div>
      <div class="import-actions">
        {#if tag.trim()}<a
            class="button primary"
            href={resolve(
              `/catalogue?scope=everything&tag=${encodeURIComponent(tag.trim())}`,
            )}>{t("Show them")}</a
          >{/if}
        <button class="button" type="button" onclick={again}
          >{t("Import another file")}</button
        >
      </div>
    {:else}
      <div class="import-file">
        <button
          class="button"
          class:primary={!inspection}
          type="button"
          disabled={busy !== ""}
          onclick={() => input?.click()}
          >{#if busy === "inspect"}<LoaderCircle
              class="spin"
              size={16}
            />{:else}<FileUp size={16} />{/if}
          {inspection
            ? t("Choose another file")
            : t("Choose a CSV file")}</button
        >
        <input
          bind:this={input}
          class="visually-hidden"
          type="file"
          accept=".csv,.tsv,.txt,text/csv"
          aria-label={t("CSV file")}
          tabindex="-1"
          onchange={(event) => {
            const chosen = event.currentTarget.files?.[0];
            event.currentTarget.value = "";
            if (chosen) void inspect(chosen);
          }}
        />
        {#if inspection && file}<span
            ><strong>{file.name}</strong>
            {t("{count, plural, one {# row} other {# rows}}", {
              count: inspection.row_count,
            })}</span
          >{/if}
      </div>

      {#if inspection}
        <fieldset class="import-columns" disabled={busy !== ""}>
          <legend>{t("What each column holds")}</legend>
          <div class="column-list">
            {#each inspection.columns as column (column.index)}
              <label class="column-row" class:unused={!column.target}>
                <span class="column-name">
                  <b
                    >{column.heading ||
                      t("Column {index}", { index: column.index + 1 })}</b
                  >
                  <small>{column.samples.join(" · ") || t("Empty")}</small>
                </span>
                <select
                  class="select"
                  value={column.target ?? ""}
                  onchange={(event) => {
                    column.target = event.currentTarget.value || null;
                    changed();
                  }}
                >
                  <option value="">{t("Leave out")}</option>
                  {#each targets as group (group.label)}
                    <optgroup label={group.label}>
                      {#each group.targets as target (target.value)}
                        <option
                          value={target.value}
                          disabled={taken.has(target.value) &&
                            column.target !== target.value}
                          >{target.label}</option
                        >
                      {/each}
                    </optgroup>
                  {/each}
                </select>
              </label>
            {/each}
          </div>
        </fieldset>

        <details open={encodingGuessed}>
          <summary>{t("Letters or numbers look wrong?")}</summary>
          {#if encodingGuessed}<p class="muted small-copy">
              {t(
                "This file does not say how its letters are stored, so Pandary guessed. Check that names with accents look right above.",
              )}
            </p>{/if}
          <div class="format-fields">
            <label class="field"
              ><span>{t("Text encoding")}</span><select
                class="select"
                value={inspection.encoding}
                disabled={busy !== ""}
                onchange={(event) =>
                  void reread(event.currentTarget, "encoding")}
              >
                <option value="utf-8">{t("Unicode (UTF-8)")}</option>
                <option value="utf-16">{t("Unicode (UTF-16)")}</option>
                <option value="windows-1250"
                  >{t("Central European Windows")}</option
                >
                <option value="windows-1252"
                  >{t("Western European Windows")}</option
                >
              </select></label
            >
            <label class="field"
              ><span>{t("Columns are separated by")}</span><select
                class="select"
                value={inspection.delimiter}
                disabled={busy !== ""}
                onchange={(event) =>
                  void reread(event.currentTarget, "delimiter")}
              >
                <option value=",">{t("Commas")}</option>
                <option value=";">{t("Semicolons")}</option>
                <option value="&#9;">{t("Tabs")}</option>
              </select></label
            >
            <label class="field"
              ><span>{t("Decimals look like")}</span><select
                class="select"
                value={String(inspection.decimal_comma)}
                disabled={busy !== ""}
                onchange={(event) => {
                  inspection!.decimal_comma =
                    event.currentTarget.value === "true";
                  changed();
                }}
              >
                <option value="false">12.5</option>
                <option value="true">12,5</option>
              </select></label
            >
          </div>
        </details>

        <fieldset
          class="import-choices"
          disabled={busy !== ""}
          onchange={changed}
        >
          <legend>{t("What to add on the way")}</legend>
          <label
            ><input type="checkbox" bind:checked={createPlaces} />
            {t("Places that do not exist yet, such as “House > Garage”")}</label
          >
          <label
            ><input type="checkbox" bind:checked={createCategories} />
            {t("Categories that do not exist yet")}</label
          >
          <label
            ><input type="checkbox" bind:checked={createCollections} />
            {t("Collections that do not exist yet")}</label
          >
          <label class="field tag-field"
            ><span>{t("Tag for every new record")}</span><input
              class="input"
              bind:value={tag}
              oninput={changed}
              maxlength="160"
            /><small
              >{t(
                "Finds everything from this import later, for example to delete it again. Leave it empty for no tag.",
              )}</small
            ></label
          >
        </fieldset>

        {#if report}
          <div class="import-report" role="status">
            <h3>
              {#if report.failed}{t(
                  "{failed, plural, one {# row needs fixing first} other {# rows need fixing first}}",
                  { failed: report.failed },
                )}{:else if blocked}{t(
                  "A column needs fixing first",
                )}{:else if report.created}{t(
                  "{created, plural, one {# new record} other {# new records}}",
                  { created: report.created },
                )}{:else}{t("Nothing new in this file")}{/if}
            </h3>
            <p class="muted small-copy">
              {#if blocked}{t(
                  "Nothing is imported until everything is right. Correct the file or the columns above, then check again.",
                )}
              {/if}
              {#if report.existing}{t(
                  "{existing, plural, one {# record is already here and left alone.} other {# records are already here and left alone.}}",
                  { existing: report.existing },
                )}
              {/if}
              {#if report.deleted}{t(
                  "{deleted, plural, one {# record was deleted here before and will stay deleted.} other {# records were deleted here before and will stay deleted.}}",
                  { deleted: report.deleted },
                )}{/if}
            </p>
            {#if newThings.length}
              <dl>
                {#each newThings as group (group.label)}
                  <dt>{group.label}</dt>
                  <dd>
                    {group.names.slice(0, 12).join(", ")}
                    {group.names.length > 12
                      ? t("and {count} more", {
                          count: group.names.length - 12,
                        })
                      : ""}
                  </dd>
                {/each}
              </dl>
            {/if}
            {#if report.issues.length}
              <ul class="issues" aria-label={t("Rows to look at")}>
                {#each report.issues as issue, index (index)}
                  <li class={issue.level}>
                    <b>{t("Row {row}", { row: issue.row })}</b>
                    <span
                      >{#if issue.column}<i class="issue-column"
                          >{issue.column}:</i
                        >
                      {/if}{issue.message}</span
                    >
                  </li>
                {/each}
              </ul>
              {#if report.issues_truncated}<p class="muted small-copy">
                  {t("Only the first {count} are listed.", {
                    count: report.issues.length,
                  })}
                </p>{/if}
            {/if}
          </div>
        {/if}

        <div class="import-actions">
          {#if importable && report}
            <button
              class="button primary"
              type="button"
              disabled={busy !== ""}
              onclick={() => void run(false)}
              >{#if busy === "import"}<LoaderCircle
                  class="spin"
                  size={16}
                />{/if}
              {t(
                "{created, plural, one {Import # record} other {Import # records}}",
                { created: report.created },
              )}</button
            >
          {:else}
            <button
              class="button primary"
              type="button"
              disabled={busy !== "" || !taken.has("name")}
              onclick={() => void run(true)}
              >{#if busy === "check"}<LoaderCircle
                  class="spin"
                  size={16}
                />{/if}
              {t("Check the list")}</button
            >
            {#if !taken.has("name")}<span class="muted small-copy"
                >{t("Choose the column that holds the name.")}</span
              >{:else}<span class="muted small-copy"
                >{t("Nothing is saved yet.")}</span
              >{/if}
          {/if}
        </div>
      {/if}
    {/if}
  </div>
</section>

<style>
  .import-card {
    margin-top: 1rem;
  }
  header {
    display: flex;
    align-items: flex-start;
    gap: 0.75rem;
    padding: 1rem;
    border-bottom: 1px solid var(--line);
  }
  h2 {
    margin: 0 0 0.25rem;
  }
  header p {
    max-width: 65ch;
    margin: 0;
  }
  .import-icon,
  .done-icon {
    display: grid;
    flex: 0 0 2.4rem;
    width: 2.4rem;
    height: 2.4rem;
    place-items: center;
    border-radius: 0.72rem;
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .import-body {
    display: grid;
    gap: 1.25rem;
    padding: 1rem;
  }
  .import-body p {
    margin: 0;
  }
  .import-file,
  .import-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.75rem;
  }
  .import-file span {
    color: var(--muted);
    font-size: 0.85rem;
    overflow-wrap: anywhere;
  }
  .import-file strong {
    margin-right: 0.35rem;
    color: var(--ink);
  }
  fieldset {
    min-width: 0;
    margin: 0;
    padding: 0;
    border: 0;
  }
  legend {
    margin-bottom: 0.6rem;
    padding: 0;
    font-weight: 690;
  }
  .column-list {
    border: 1px solid var(--line);
    border-radius: 0.7rem;
    overflow: hidden;
  }
  .column-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(10rem, 16rem);
    align-items: center;
    gap: 1rem;
    padding: 0.55rem 0.8rem;
  }
  .column-row + .column-row {
    border-top: 1px solid var(--line);
  }
  .column-name {
    min-width: 0;
  }
  .column-name b,
  .column-name small {
    display: block;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .column-name b {
    font-weight: 650;
  }
  .column-name small {
    margin-top: 0.1rem;
    color: var(--muted);
    font-size: 0.78rem;
  }
  .column-row.unused b {
    color: var(--muted);
    font-weight: 500;
  }
  details summary {
    width: fit-content;
    color: var(--accent-ink);
    font-size: 0.85rem;
    font-weight: 650;
    cursor: pointer;
  }
  .format-fields {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 13rem), 1fr));
    gap: 0.75rem;
    margin-top: 0.75rem;
  }
  .import-choices {
    display: grid;
    gap: 0.6rem;
  }
  .import-choices label:not(.field) {
    display: flex;
    align-items: center;
    gap: 0.55rem;
    font-size: 0.88rem;
    cursor: pointer;
  }
  .tag-field {
    max-width: 26rem;
    margin-top: 0.4rem;
  }
  .tag-field small {
    color: var(--muted);
  }
  .import-report {
    display: grid;
    gap: 0.65rem;
    padding: 1rem;
    border: 1px solid var(--line);
    border-radius: 0.7rem;
    background: var(--raised);
  }
  .import-report h3 {
    margin: 0;
    font-size: 1rem;
  }
  dl {
    display: grid;
    grid-template-columns: max-content minmax(0, 1fr);
    gap: 0.3rem 0.9rem;
    margin: 0;
    font-size: 0.85rem;
  }
  dt {
    color: var(--muted);
  }
  dd {
    margin: 0;
    overflow-wrap: anywhere;
  }
  .issues {
    display: grid;
    gap: 0;
    max-height: 20rem;
    margin: 0;
    padding: 0;
    overflow-y: auto;
    font-size: 0.85rem;
    list-style: none;
  }
  .issues li {
    display: grid;
    grid-template-columns: 5rem minmax(0, 1fr);
    gap: 0.6rem;
    padding: 0.45rem 0;
    border-top: 1px solid var(--line);
    overflow-wrap: anywhere;
  }
  .issues b {
    font-weight: 650;
  }
  .issues .error b {
    color: var(--danger);
  }
  .issues .info {
    color: var(--muted);
  }
  .issue-column {
    margin-right: 0.25rem;
    font-style: normal;
    font-weight: 650;
  }
  .import-done {
    display: flex;
    align-items: flex-start;
    gap: 0.75rem;
  }
  @media (max-width: 560px) {
    .column-row {
      grid-template-columns: minmax(0, 1fr);
      gap: 0.4rem;
    }
    dl {
      grid-template-columns: minmax(0, 1fr);
      gap: 0.1rem;
    }
    dd {
      margin-bottom: 0.4rem;
    }
  }
</style>
