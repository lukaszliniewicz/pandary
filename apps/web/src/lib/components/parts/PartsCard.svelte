<script lang="ts">
  import PackageOpen from "@lucide/svelte/icons/package-open";
  import Plus from "@lucide/svelte/icons/plus";
  import RefreshCw from "@lucide/svelte/icons/refresh-cw";
  import Undo2 from "@lucide/svelte/icons/undo-2";
  import { tick, untrack } from "svelte";
  import { resolve } from "$app/paths";
  import { api, mediaUrl } from "$lib/api/client";
  import { repeatableCommands } from "$lib/api/catalogueCommands";
  import type {
    FittedPart,
    LeftAs,
    LocationNode,
    NodeParts,
  } from "$lib/api/types";
  import RecordMoveDialog from "$lib/components/catalogue/RecordMoveDialog.svelte";
  import LoadError, { failureReason } from "$lib/components/LoadError.svelte";
  import PickRecordDialog from "$lib/components/parts/PickRecordDialog.svelte";
  import TakeApartDialog from "$lib/components/parts/TakeApartDialog.svelte";
  import { changedMeanwhile } from "$lib/loans";
  import {
    FATES,
    fitCommand,
    LEFT_AS,
    partFate,
    partPeriod,
    type PickedRecord,
  } from "$lib/parts";
  import { formatCode } from "$lib/recordCodes";
  import { recordTitle } from "$lib/recordTitle";
  import { notify } from "$lib/stores/toasts";
  import { t, tc } from "$lib/i18n";

  interface Props {
    whole: {
      id: string;
      title: string;
      version: number;
      archived: boolean;
      /** Something is or was a part of it; otherwise there is nothing to show. */
      hadParts: boolean;
    };
    places: readonly LocationNode[];
    /** Opens the search for a new part, also from outside this card. */
    adding?: boolean;
    takingApart?: boolean;
    /** Reloads the record this card is on. */
    onchange: () => void | Promise<void>;
  }

  let {
    whole,
    places,
    adding = $bindable(false),
    takingApart = $bindable(false),
    onchange,
  }: Props = $props();

  let content = $state.raw<NodeParts | null>(null);
  let problem = $state("");
  let busyId = $state("");
  let replacing = $state.raw<FittedPart | null>(null);
  let placing = $state.raw<FittedPart | null>(null);
  let oldOne = $state<LeftAs | "back">("worn_out");
  let latest = 0;

  const name = (part: { title: string | null }): string =>
    recordTitle(part.title, t("Part"));

  async function load(): Promise<void> {
    const mine = ++latest;
    if (!whole.hadParts) {
      [content, problem] = [null, ""];
      return;
    }
    try {
      const read = await api<NodeParts>(`/nodes/${whole.id}/parts`);
      if (mine === latest) [content, problem] = [read, ""];
    } catch (error) {
      if (mine === latest) problem = failureReason(error);
    }
  }

  // A part that wore out or moved leaves this record's version as it was, so
  // every reload of the record asks again.
  $effect(() => {
    void whole;
    untrack(() => void load());
  });

  const send = repeatableCommands();

  /** Two parts out of one lot have the same name, so buttons also say the code. */
  const label = (part: FittedPart): string =>
    part.code ? `${name(part)}, ${formatCode(part.code)}` : name(part);

  let heading = $state<HTMLElement>();
  /** The pressed button went with its part, so the keyboard goes on from the heading. */
  async function reload(): Promise<void> {
    await onchange();
    await load();
    await tick();
    if (document.activeElement === document.body) heading?.focus();
  }

  async function add(records: PickedRecord[]): Promise<string | null> {
    try {
      await send(records.map((record) => fitCommand(record, whole.id)));
    } catch (error) {
      return failureReason(error).replace(
        /^Command \d+ \(\w+\) failed:\s*/,
        "",
      );
    }
    adding = false;
    notify(
      records.length === 1
        ? t("“{title}” is a part of it now.", { title: records[0]!.title })
        : t("{count, plural, one {# part added.} other {# parts added.}}", {
            count: records.length,
          }),
      "positive",
    );
    await onchange();
    return null;
  }

  async function replace([record]: PickedRecord[]): Promise<string | null> {
    const old = replacing;
    if (!old || !record) return null;
    try {
      await send([
        oldOne === "back"
          ? {
              op: "move",
              node: old.id,
              to: old.kept_before?.id ?? null,
              expected_version: old.version,
            }
          : {
              op: "archive",
              node: old.id,
              reason: oldOne,
              expected_version: old.version,
            },
        fitCommand(record, whole.id),
      ]);
    } catch (error) {
      return changedMeanwhile(error);
    }
    replacing = null;
    notify(
      t("“{title}” replaced “{old}”.", { title: record.title, old: name(old) }),
      "positive",
    );
    await reload();
    return null;
  }

  /** Back to its old place at once; only a part that never had one needs a question. */
  async function takeOut(
    part: FittedPart,
    to: string | null,
    message: string,
  ): Promise<boolean> {
    if (busyId) return false;
    busyId = part.id;
    try {
      const { nodes } = await send([
        {
          op: "move",
          node: part.id,
          to,
          expected_version: part.version,
          reason: `Taken out of ${whole.title}`,
        },
      ]);
      const version = nodes.find(({ id }) => id === part.id)?.version;
      const undo = async (): Promise<void> => {
        try {
          await send([
            {
              op: "move",
              node: part.id,
              to: whole.id,
              as_part: true,
              ...(version ? { expected_version: version } : {}),
            },
          ]);
        } catch (error) {
          notify(changedMeanwhile(error), "danger");
        }
        await onchange();
      };
      notify(message, "positive", 10_000, {
        label: t("Undo"),
        run: () => void undo(),
      });
      await reload();
      return true;
    } catch (error) {
      notify(changedMeanwhile(error), "danger");
      await onchange();
      return false;
    } finally {
      busyId = "";
    }
  }
</script>

{#if problem && !content}
  <LoadError
    message={t("Could not load Its parts.")}
    reason={problem}
    onretry={() => void load()}
  />
{:else if content && (content.parts.length || content.earlier.length)}
  <section class="card parts" aria-label={t("Parts")}>
    <header>
      <h2 bind:this={heading} tabindex="-1">{t("Parts")}</h2>
      {#if !whole.archived}<div class="actions">
          <button
            class="button small"
            type="button"
            onclick={() => (adding = true)}
            ><Plus size={15} /> {t("Add a part")}</button
          >{#if content.parts.length}<button
              class="button ghost small"
              type="button"
              onclick={() => (takingApart = true)}>{t("Take apart…")}</button
            >{/if}
        </div>{/if}
    </header>
    {#if content.parts.length}
      <ul>
        {#each content.parts as part (part.id)}
          <li>
            <a href={resolve("/catalogue/[id]", { id: part.id })}>
              <span class="photo">
                {#if part.representative_media_id}<img
                    src={mediaUrl(part.representative_media_id, "thumbnail")}
                    alt=""
                  />{:else}<PackageOpen size={20} />{/if}
              </span>
              <span class="what">
                <strong
                  >{name(part)}{#if part.code}<span class="chip"
                      >{formatCode(part.code)}</span
                    >{/if}</strong
                >
                <small
                  >{#if partPeriod(part)}<span>{partPeriod(part)}</span
                    >{/if}{#if part.part_count}<span
                      >{t(
                        "It has {count, plural, one {# part} other {# parts}} of its own.",
                        { count: part.part_count },
                      )}</span
                    >{/if}</small
                >
              </span>
            </a>
            {#if !whole.archived}<span class="actions">
                <button
                  class="button ghost small"
                  type="button"
                  disabled={Boolean(busyId)}
                  onclick={() => {
                    oldOne = "worn_out";
                    replacing = part;
                  }}
                  aria-label={t("Replace {part}", { part: label(part) })}
                  ><RefreshCw size={15} /> {t("Replace…")}</button
                >
                <button
                  class="button ghost small"
                  type="button"
                  disabled={Boolean(busyId)}
                  title={part.kept_before
                    ? part.kept_before.title
                      ? t("Back to {title}", { title: part.kept_before.title })
                      : t("Back to its old place")
                    : t("Choose where it goes")}
                  aria-label={t("Take out {part}", { part: label(part) })}
                  onclick={() =>
                    part.kept_before
                      ? void takeOut(
                          part,
                          part.kept_before.id,
                          part.kept_before.title
                            ? t("“{part}” is back in {title}.", {
                                part: name(part),
                                title: part.kept_before.title,
                              })
                            : t("“{part}” is back in its old place.", {
                                part: name(part),
                              }),
                        )
                      : (placing = part)}
                  ><Undo2 size={15} /> {t("Take out")}</button
                >
              </span>{/if}
          </li>
        {/each}
      </ul>
    {:else}
      <p class="muted none">{t("Nothing is fitted in it now.")}</p>
    {/if}
    {#if content.earlier.length}
      <details>
        <summary
          >{t("{count, plural, one {# earlier part} other {# earlier parts}}", {
            count: content.earlier.length,
          })}</summary
        >
        <ul class="earlier">
          {#each content.earlier as part (part.id)}
            <li>
              <a href={resolve("/catalogue/[id]", { id: part.id })}
                >{name(part)}</a
              >
              <small>{partPeriod(part)}, {partFate(part)}</small>
            </li>
          {/each}
        </ul>
      </details>
    {/if}
  </section>
{/if}

{#if adding}
  <PickRecordDialog
    title={t("Parts of “{title}”", { title: whole.title })}
    hint={t("Choose what is fitted in it. Each keeps its own record.")}
    several
    takesFromLots
    exclude={[whole.id, ...(content?.parts.map(({ id }) => id) ?? [])]}
    action={(count) =>
      count > 1
        ? t("Add {count, plural, one {# part} other {# parts}}", { count })
        : t("Add as a part")}
    onclose={() => (adding = false)}
    onpick={add}
  />
{/if}
{#if replacing}
  {@const old = replacing}
  <PickRecordDialog
    title={t("Replace “{old}”", { old: name(old) })}
    hint={t("Choose the new part.")}
    takesFromLots
    exclude={[whole.id, ...(content?.parts.map(({ id }) => id) ?? [])]}
    action={() => tc("part", "Replace")}
    onclose={() => (replacing = null)}
    onpick={replace}
  >
    {#snippet more()}
      <label class="field"
        ><span>{t("The old one")}</span><select
          class="select"
          bind:value={oldOne}
          >{#each FATES as fate (fate)}<option value={fate}
              >{LEFT_AS[fate]}</option
            >{/each}<option value="back"
            >{old.kept_before
              ? old.kept_before.title
                ? t("Goes back to {title}", { title: old.kept_before.title })
                : t("Goes back to its old place")
              : t("Stays, without a place")}</option
          ></select
        ></label
      >
    {/snippet}
  </PickRecordDialog>
{/if}
{#if placing}
  {@const part = placing}
  <RecordMoveDialog
    records={[{ id: part.id, title: name(part), parentId: whole.id }]}
    nodes={places}
    onclose={() => (placing = null)}
    onmove={(to) => {
      const place = places.find(({ id }) => id === to)?.name;
      return takeOut(
        part,
        to,
        to === null
          ? t("“{part}” is out of it and loose.", { part: name(part) })
          : place
            ? t("“{part}” is in {name}.", { part: name(part), name: place })
            : t("“{part}” is in its new place.", { part: name(part) }),
      );
    }}
  />
{/if}
{#if takingApart && content}
  <TakeApartDialog
    {whole}
    parts={content.parts}
    onclose={() => (takingApart = false)}
    ondone={(archived) => {
      takingApart = false;
      notify(
        archived
          ? t("Taken apart. Its parts are back and the record is archived.")
          : t("Taken apart. Its parts are back."),
        "positive",
      );
      void reload();
    }}
  />
{/if}

<style>
  .parts {
    margin-bottom: 1.2rem;
    padding: 0.9rem 0 0;
  }
  header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 0.4rem 1rem;
    padding: 0 1.1rem 0.75rem;
  }
  h2 {
    margin: 0;
    font-size: 1rem;
  }
  ul {
    margin: 0;
    padding: 0;
    list-style: none;
  }
  li {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: center;
    gap: 0.4rem 0.75rem;
    padding: 0.55rem 0.8rem 0.55rem 1.1rem;
    border-top: 1px solid var(--line);
  }
  li > a {
    display: grid;
    min-width: 0;
    grid-template-columns: 2.8rem minmax(0, 1fr);
    align-items: center;
    gap: 0.75rem;
  }
  li > a:hover strong,
  .earlier a {
    text-decoration: underline;
    text-underline-offset: 0.18em;
  }
  .photo {
    display: grid;
    width: 2.8rem;
    height: 2.8rem;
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
  .what {
    display: grid;
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .chip {
    margin-left: 0.45rem;
  }
  small {
    color: var(--muted);
  }
  .what small span {
    display: block;
  }
  .actions {
    display: flex;
    gap: 0.3rem;
  }
  .none {
    margin: 0;
    padding: 0 1.1rem 0.9rem;
  }
  details {
    border-top: 1px solid var(--line);
  }
  summary {
    padding: 0.7rem 1.1rem;
    color: var(--muted);
    cursor: pointer;
  }
  .earlier li {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    padding-right: 1.1rem;
  }
  .earlier a {
    display: inline;
    overflow-wrap: anywhere;
  }
  @media (max-width: 640px) {
    li {
      grid-template-columns: minmax(0, 1fr);
    }
    li > .actions {
      margin-left: 2.9rem;
    }
  }
</style>
