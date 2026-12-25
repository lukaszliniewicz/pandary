<script lang="ts">
  import { resolve } from "$app/paths";
  import Crop from "@lucide/svelte/icons/crop";
  import GitFork from "@lucide/svelte/icons/git-fork";
  import GitMerge from "@lucide/svelte/icons/git-merge";
  import History from "@lucide/svelte/icons/history";
  import type { NodeDetail } from "$lib/api/types";
  import { locale, t } from "$lib/i18n";
  import { kindName } from "$lib/i18n/builtInNames";
  interface Props {
    events: NodeDetail["lineage_events"];
    nodeId: string;
    display: (value: unknown) => string;
  }
  const { events, nodeId, display }: Props = $props();

  function lineageConflicts(
    event: NodeDetail["lineage_events"][number],
  ): Record<string, unknown>[] {
    const value = event.detail.conflicts;
    return Array.isArray(value)
      ? value.filter(
          (entry): entry is Record<string, unknown> =>
            entry !== null &&
            typeof entry === "object" &&
            !Array.isArray(entry),
        )
      : [];
  }

  function orderedLineageMembers(
    event: NodeDetail["lineage_events"][number],
  ): NodeDetail["lineage_events"][number]["members"] {
    const rank = { source: 0, target: 1, result: 2 } as const;
    return [...event.members].sort(
      (left, right) =>
        rank[left.role] - rank[right.role] || left.position - right.position,
    );
  }

  /** How many were taken from a lot, when that is what the split was. */
  const takenCount = (
    event: NodeDetail["lineage_events"][number],
  ): number | null =>
    typeof event.detail.taken === "number" ? event.detail.taken : null;

  const KIND_KEYS: Record<string, string> = {
    place: "Place",
    room: "Room",
    shelf: "Shelf",
    cabinet: "Cabinet",
    drawer: "Drawer",
    box: "Box",
    item: "Item",
    book: "Book",
    document: "Document",
  };

  function snapshotKind(key: unknown): string {
    return typeof key === "string" && key
      ? kindName(KIND_KEYS[key] ?? key)
      : "";
  }

  function eventTypeLabel(type: string): string {
    if (type === "split") return t("split event");
    if (type === "crop") return t("crop event");
    if (type === "merge") return t("merge event");
    return t("{eventType} event", { eventType: type });
  }

  function snapshotText(snapshot: Record<string, unknown>): string {
    const pieces = [snapshotKind(snapshot.kind_key), snapshot.title].filter(
      (value): value is string => typeof value === "string" && Boolean(value),
    );
    if (typeof snapshot.quantity === "number")
      pieces.push(t("quantity {quantity}", { quantity: snapshot.quantity }));
    return pieces.join(" · ") || t("Catalogue record");
  }
</script>

{#if events.length}
  <section class="lineage-list">
    {#each events as event (event.id)}
      <article class="card lineage-event">
        <header>
          <span class="lineage-icon"
            >{#if event.event_type === "split"}<GitFork
                size={19}
              />{:else if event.event_type === "crop"}<Crop
                size={19}
              />{:else}<GitMerge size={19} />{/if}</span
          >
          <div>
            <p class="eyebrow">{eventTypeLabel(event.event_type)}</p>
            <h2>
              {takenCount(event) !== null
                ? t("{count} taken from a lot", {
                    count: takenCount(event),
                  })
                : event.event_type === "split"
                  ? t("One record became several")
                  : event.event_type === "crop"
                    ? t("A photo was cropped for the cover")
                    : t("Duplicate records were consolidated")}
            </h2>
            <time datetime={event.occurred_at}
              >{new Date(event.occurred_at).toLocaleString(locale())}</time
            >
          </div>
          {#if lineageConflicts(event).length}<span class="status-pill warning"
              >{t(
                "{count, plural, one {# preserved conflict} other {# preserved conflicts}}",
                { count: lineageConflicts(event).length },
              )}</span
            >{/if}
        </header>
        {#if typeof event.detail.note === "string" && event.detail.note}<p
            class="lineage-note"
          >
            {event.detail.note}
          </p>{/if}
        <!-- A crop changes only this record, so there is no one else to list. -->
        {#if event.event_type !== "crop"}<div class="lineage-members">
            {#each orderedLineageMembers(event) as member (`${member.role}:${member.node_id}`)}
              <a
                href={resolve("/catalogue/[id]", { id: member.node_id })}
                class:current-lineage-node={member.node_id === nodeId}
              >
                <span
                  >{member.role === "source"
                    ? takenCount(event) !== null
                      ? t("The lot")
                      : t("Source")
                    : member.role === "target"
                      ? t("Kept target")
                      : t("Result")}</span
                >
                <strong>{snapshotText(member.snapshot)}</strong>
                <small
                  >{t("{node} · version {version}", {
                    node:
                      member.node_id === nodeId
                        ? t("This record")
                        : member.node_id.slice(0, 8),
                    version: display(member.snapshot.version),
                  })}</small
                >
              </a>
            {/each}
          </div>{/if}
        {#if lineageConflicts(event).length}
          <details class="lineage-conflicts">
            <summary
              >{t(
                "Review metadata that was deliberately not overwritten",
              )}</summary
            >{#each lineageConflicts(event) as conflict, index (index)}<div>
                <strong
                  >{String(
                    conflict.key ?? conflict.value_type ?? t("Metadata"),
                  )}</strong
                ><span
                  >{t("Kept: {target}", {
                    target: display(conflict.target),
                  })}</span
                ><small
                  >{t("Source values: {sources}", {
                    sources: display(conflict.sources),
                  })}</small
                >
              </div>{/each}
          </details>
        {/if}
      </article>
    {/each}
  </section>
{:else}
  <section class="card empty-state">
    <div class="empty-state-copy">
      <span class="empty-state-icon"><History size={24} /></span>
      <h2>{t("No split or merge history")}</h2>
      <p>{t("This record has not been structurally changed.")}</p>
    </div>
  </section>
{/if}

<style>
  .lineage-list {
    display: grid;
    gap: 0.8rem;
  }
  .lineage-event {
    overflow: hidden;
  }
  .lineage-event > header {
    display: flex;
    align-items: center;
    gap: 0.7rem;
    padding: 0.9rem 1rem;
    border-bottom: 1px solid var(--line);
    background: var(--raised);
  }
  .lineage-event > header > div {
    display: grid;
    margin-right: auto;
  }
  .lineage-event h2 {
    margin: 0;
    font-size: 0.9rem;
  }
  .lineage-event time {
    color: var(--muted);
    font-size: 0.65rem;
  }
  .lineage-icon {
    display: grid;
    width: 2.5rem;
    height: 2.5rem;
    place-items: center;
    border-radius: 0.65rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .lineage-note {
    margin: 0;
    padding: 0.75rem 1rem;
    border-bottom: 1px solid var(--line);
    color: var(--muted);
    font-size: 0.75rem;
  }
  .lineage-members {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(13rem, 1fr));
    gap: 1px;
    background: var(--line);
  }
  .lineage-members a {
    display: grid;
    gap: 0.15rem;
    padding: 0.75rem;
    background: var(--raised);
  }
  .lineage-members a.current-lineage-node {
    background: var(--accent-wash);
  }
  .lineage-members span,
  .lineage-members small {
    color: var(--muted);
    font-size: 0.63rem;
    text-transform: capitalize;
  }
  .lineage-members strong {
    font-size: 0.76rem;
  }
  .lineage-conflicts {
    margin: 0.75rem 1rem;
  }
  .lineage-conflicts summary {
    cursor: pointer;
    color: var(--warning);
    font-size: 0.72rem;
    font-weight: 700;
  }
  .lineage-conflicts div {
    display: grid;
    grid-template-columns: minmax(8rem, 0.4fr) 1fr 1.5fr;
    gap: 0.6rem;
    padding: 0.55rem 0;
    border-bottom: 1px solid var(--line);
    font-size: 0.7rem;
  }
  .lineage-conflicts small {
    color: var(--muted);
    overflow-wrap: anywhere;
  }
  @container (max-width: 52rem) {
    .lineage-conflicts div {
      grid-template-columns: 1fr;
    }
  }
</style>
