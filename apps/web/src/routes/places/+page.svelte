<script lang="ts">
  import Dialog from "$lib/components/Dialog.svelte";
  import Archive from "@lucide/svelte/icons/archive";
  import ArchiveRestore from "@lucide/svelte/icons/archive-restore";
  import BookOpen from "@lucide/svelte/icons/book-open";
  import Box from "@lucide/svelte/icons/box";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import Coins from "@lucide/svelte/icons/coins";
  import HandHelping from "@lucide/svelte/icons/hand-helping";
  import ShoppingCart from "@lucide/svelte/icons/shopping-cart";
  import DoorOpen from "@lucide/svelte/icons/door-open";
  import FileText from "@lucide/svelte/icons/file-text";
  import Inbox from "@lucide/svelte/icons/inbox";
  import Library from "@lucide/svelte/icons/library";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import MapPin from "@lucide/svelte/icons/map-pin";
  import Package from "@lucide/svelte/icons/package";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Plus from "@lucide/svelte/icons/plus";
  import Shapes from "@lucide/svelte/icons/shapes";
  import SlidersHorizontal from "@lucide/svelte/icons/sliders-horizontal";
  import Warehouse from "@lucide/svelte/icons/warehouse";
  import X from "@lucide/svelte/icons/x";
  import { onMount } from "svelte";
  import { api, ApiError, mediaUrl } from "$lib/api/client";
  import { runCatalogueCommands } from "$lib/api/catalogueCommands";
  import { newUuid } from "$lib/browserCrypto";
  import type {
    Collection,
    LocationTree,
    NodeDetail,
    NodeKind,
    PrintingPolicy,
    RecordCodeSettings,
  } from "$lib/api/types";
  import PageHeader from "$lib/components/PageHeader.svelte";
  import { authState } from "$lib/stores/auth";
  import { notify } from "$lib/stores/toasts";
  import { printLabel } from "$lib/labelPrint";

  import { resolve } from "$app/paths";
  import {
    emptyTypeDraft,
    flattenPlaces,
    typeDetail,
    typeDraftFor,
    typePayload,
    type ManagedNodeKind,
    type TypeDraft,
  } from "$lib/places";
  import {
    codeSubstitutionNotice,
    formatCode,
    withCode,
  } from "$lib/recordCodes";
  import { recordTitle } from "$lib/recordTitle";
  import { t, tc } from "$lib/i18n";
  import { kindName } from "$lib/i18n/builtInNames";
  const knownIcons: Record<string, typeof Box> = {
    "map-pin": MapPin,
    "door-open": DoorOpen,
    library: Library,
    archive: Archive,
    inbox: Inbox,
    package: Package,
    shapes: Shapes,
    "book-open": BookOpen,
    "file-text": FileText,
  };
  const iconChoices = Object.keys(knownIcons);

  let tree: LocationTree = $state({ nodes: [], roots: [] });
  let collections: Collection[] = $state([]);
  let activeView: "locations" | "collections" = $state("locations");
  let activeKinds: NodeKind[] = $state([]);
  let managedKinds: ManagedNodeKind[] = $state([]);
  let loading = $state(true);
  let dialogOpen = $state(false);
  let saving = $state(false);
  let name = $state("");
  let kind = $state("");
  let parentId = $state("");
  let code = $state("");
  let codeSettings: RecordCodeSettings | null = $state(null);
  let manageOpen = $state(false);
  let managingLoading = $state(false);
  let typeDialogOpen = $state(false);
  let typeSaving = $state(false);
  let typeActionId = $state<string | null>(null);
  let editingKind: ManagedNodeKind | null = $state(null);
  let typeDraft: TypeDraft = $state(emptyTypeDraft());
  let collectionDialogOpen = $state(false);
  let collectionSaving = $state(false);
  let collectionName = $state("");
  let editingCollection: Collection | null = $state(null);
  let collectionConflict = $state("");
  let collectionActionId = $state<string | null>(null);

  const canManageTypes = $derived(
    $authState.status === "authenticated" &&
      ["owner", "admin"].includes($authState.session.role),
  );
  const placeKinds = $derived(
    activeKinds.filter(
      (candidate) => candidate.is_structural || candidate.suggests_children,
    ),
  );
  const defaultKindKey = $derived(
    placeKinds[0]?.key ?? activeKinds[0]?.key ?? "",
  );

  const flattened = $derived(flattenPlaces(tree));
  const writeBusy = $derived(
    saving ||
      collectionSaving ||
      collectionActionId !== null ||
      typeSaving ||
      typeActionId !== null,
  );
  let disposed = false;
  let treeRead = 0;
  let collectionRead = 0;
  let kindRead = 0;
  let managedRead = 0;
  let collectionIntent: {
    signature: string;
    request: Parameters<typeof api>[1];
  } | null = null;
  let placeIntent: {
    signature: string;
    id: string;
    operationId: string;
  } | null = null;

  onMount(() => {
    void load();
    void loadCodeSettings();
    return () => {
      disposed = true;
      treeRead++;
      collectionRead++;
      kindRead++;
      managedRead++;
    };
  });

  async function load(): Promise<void> {
    if (disposed) return;
    const request = ++treeRead;
    const kinds = ++kindRead;
    loading = true;
    try {
      const [nextTree, nextKinds] = await Promise.all([
        api<LocationTree>("/locations/tree"),
        api<NodeKind[]>("/nodes/kinds"),
      ]);
      if (disposed || request !== treeRead) return;
      tree = nextTree;
      if (kinds === kindRead) activeKinds = nextKinds;
    } catch (error) {
      if (!disposed && request === treeRead)
        notify(
          error instanceof Error ? error.message : t("Could not load places"),
          "danger",
        );
    } finally {
      if (!disposed && request === treeRead) loading = false;
    }
  }
  async function loadCodeSettings(): Promise<void> {
    try {
      const value = await api<RecordCodeSettings>("/catalogue/code-settings");
      if (!disposed) codeSettings = value;
    } catch {
      // Only the Code placeholder depends on it; the server default applies.
    }
  }
  async function loadCollections(): Promise<boolean> {
    if (disposed) return false;
    const request = ++collectionRead;
    try {
      const result = await api<Collection[]>(
        "/collections?include_archived=true",
      );
      if (disposed || request !== collectionRead) return false;
      collections = result;
      return true;
    } catch (error) {
      if (!disposed && request === collectionRead)
        notify(
          error instanceof Error
            ? error.message
            : t("Could not load collections"),
          "danger",
        );
      return false;
    }
  }
  async function loadManaged(): Promise<boolean> {
    if (disposed) return false;
    const request = ++managedRead;
    managingLoading = true;
    try {
      const result = await api<ManagedNodeKind[]>("/nodes/kinds/manage");
      if (disposed || request !== managedRead) return false;
      managedKinds = result;
      return true;
    } catch (error) {
      if (!disposed && request === managedRead)
        notify(
          error instanceof Error
            ? error.message
            : t("Could not load place types"),
          "danger",
        );
      return false;
    } finally {
      if (!disposed && request === managedRead) managingLoading = false;
    }
  }
  async function refreshActiveKinds(): Promise<void> {
    if (disposed) return;
    const request = ++kindRead;
    const result = await api<NodeKind[]>("/nodes/kinds");
    if (!disposed && request === kindRead) activeKinds = result;
  }
  function showView(next: "locations" | "collections"): void {
    if (writeBusy) return;
    activeView = next;
    if (next === "collections") void loadCollections();
  }
  function openCollectionEditor(value: Collection | null = null): void {
    if (writeBusy) return;
    editingCollection = value;
    collectionName = value?.display_name ?? "";
    collectionConflict = "";
    collectionIntent = null;
    collectionDialogOpen = true;
  }
  async function saveCollection(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    const displayName = collectionName.trim();
    if (disposed || writeBusy || !displayName) return;
    const target = editingCollection;
    const signature = JSON.stringify({
      id: target?.id,
      revision: target?.revision,
      displayName,
    });
    if (!collectionIntent || collectionIntent.signature !== signature) {
      const operationId = newUuid();
      collectionIntent = {
        signature,
        request: {
          method: target ? "PATCH" : "POST",
          headers: { "Idempotency-Key": operationId },
          json: target
            ? {
                operation_id: operationId,
                expected_revision: target.revision,
                display_name: displayName,
              }
            : {
                id: newUuid(),
                operation_id: operationId,
                display_name: displayName,
              },
        },
      };
    }
    collectionSaving = true;
    collectionRead++;
    collectionConflict = "";
    try {
      const saved = await api<Collection>(
        target ? `/collections/${target.id}` : "/collections",
        collectionIntent.request,
      );
      if (disposed) return;
      collections = target
        ? collections.map((value) => (value.id === saved.id ? saved : value))
        : [...collections.filter((value) => value.id !== saved.id), saved];
      collectionDialogOpen = false;
      editingCollection = null;
      collectionIntent = null;
      notify(
        target
          ? t("{name} updated.", { name: saved.display_name })
          : t("{name} created.", { name: saved.display_name }),
        "positive",
      );
    } catch (error) {
      if (disposed) return;
      if (error instanceof ApiError && [400, 409, 422].includes(error.status))
        collectionIntent = null;
      if (error instanceof ApiError && error.status === 409 && target) {
        const loaded = await loadCollections();
        if (disposed) return;
        const refreshed = loaded
          ? collections.find((value) => value.id === target.id)
          : null;
        if (refreshed) {
          editingCollection = refreshed;
          collectionConflict = t(
            "This collection changed elsewhere. The latest version is loaded; review your draft and save again.",
          );
        } else
          collectionConflict = t(
            "This collection changed elsewhere and could not be refreshed. Review the collection list before continuing.",
          );
        notify(
          t(
            "Collection changed elsewhere; review the draft before saving again.",
          ),
          "warning",
        );
      } else
        notify(
          error instanceof Error
            ? error.message
            : t("Could not save collection"),
          "danger",
        );
    } finally {
      if (!disposed) collectionSaving = false;
    }
  }
  async function changeCollectionLifecycle(value: Collection): Promise<void> {
    if (disposed || writeBusy) return;
    collectionActionId = value.id;
    collectionRead++;
    const action = value.archived_at ? "restore" : "archive";
    const operationId = newUuid();
    try {
      const saved = await api<Collection>(
        `/collections/${value.id}/${action}`,
        {
          method: "POST",
          headers: { "Idempotency-Key": operationId },
          json: {
            operation_id: operationId,
            expected_revision: value.revision,
          },
        },
      );
      if (disposed) return;
      collections = collections.map((candidate) =>
        candidate.id === saved.id ? saved : candidate,
      );
      notify(
        action === "archive"
          ? t("{name} archived.", { name: saved.display_name })
          : t("{name} restored.", { name: saved.display_name }),
        "positive",
      );
    } catch (error) {
      if (disposed) return;
      notify(
        error instanceof Error
          ? error.message
          : action === "archive"
            ? t("Could not archive collection")
            : t("Could not restore collection"),
        "danger",
      );
      await loadCollections();
    } finally {
      if (!disposed) collectionActionId = null;
    }
  }
  function openCreate(preset?: string, parent: string | null = null): void {
    if (writeBusy) return;
    kind =
      preset !== undefined && activeKinds.some((value) => value.key === preset)
        ? preset
        : defaultKindKey;
    parentId = parent ?? "";
    name = "";
    code = "";
    placeIntent = null;
    dialogOpen = true;
  }
  async function createPlace(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (disposed || writeBusy || !kind || !name.trim()) return;
    const input = {
      parent_id: parentId || null,
      kind_key: kind,
      provisional_name: name.trim(),
      properties: {},
    };
    const requestedCode = code.trim();
    const signature = JSON.stringify({ ...input, code: requestedCode });
    if (!placeIntent || placeIntent.signature !== signature) {
      placeIntent = { signature, id: newUuid(), operationId: newUuid() };
    }
    const intent = placeIntent;
    saving = true;
    treeRead++;
    loading = false;
    try {
      let substitution: string | null = null;
      if (requestedCode) {
        // A chosen code goes through the command batch so it is set atomically.
        const receipt = await runCatalogueCommands(
          [
            {
              op: "create",
              id: intent.id,
              name: input.provisional_name,
              kind: input.kind_key,
              parent: input.parent_id,
              code: requestedCode,
              // Adding inside a record that is not yet a container promotes it,
              // matching what a plain create already allows.
              promote_parent: tree.nodes.some(
                (value) =>
                  value.id === input.parent_id && value.is_container === false,
              ),
            },
          ],
          { operationId: intent.operationId },
        );
        substitution = codeSubstitutionNotice(
          requestedCode,
          receipt.results[0]?.code,
          "place",
        );
      } else {
        await api<NodeDetail>("/nodes", {
          method: "POST",
          headers: { "Idempotency-Key": intent.operationId },
          json: { id: intent.id, operation_id: intent.operationId, ...input },
        });
      }
      if (disposed) return;
      placeIntent = null;
      const labelled = await labelNewPlace(
        intent.id,
        input.provisional_name,
        input.kind_key,
        substitution,
      );
      if (!labelled) {
        if (substitution)
          notify(
            `${t("{name} created.", { name: input.provisional_name })} ${substitution}`,
            "warning",
          );
        else
          notify(
            t("{name} created.", { name: input.provisional_name }),
            "positive",
          );
      }
      await load();
      if (!disposed) dialogOpen = false;
    } catch (error) {
      if (disposed) return;
      if (error instanceof ApiError && [400, 422].includes(error.status))
        placeIntent = null;
      notify(
        error instanceof Error ? error.message : t("Could not create place"),
        "danger",
      );
    } finally {
      if (!disposed) saving = false;
    }
  }
  /**
   * Gives a new place of a type that is labelled by default its label at
   * once, so there is nothing left to queue or find later. The workspace's
   * print policy may already have sent it to the phone printer; the browser
   * can print it too. Returns false when no label was made.
   */
  async function labelNewPlace(
    nodeId: string,
    title: string,
    kindKey: string,
    substitution: string | null,
  ): Promise<boolean> {
    if (
      !activeKinds.some(
        (value) => value.key === kindKey && value.label_by_default,
      )
    )
      return false;
    let label: { human_code: string; payload: string } | undefined;
    try {
      [label] = await api<Array<{ human_code: string; payload: string }>>(
        "/labels",
        {
          method: "POST",
          json: { node_id: nodeId, count: 1, template_revision: "standard-v1" },
        },
      );
    } catch (error) {
      notify(
        error instanceof Error
          ? t(
              "{title} created, but its label could not be made: {message}. Add one from the record.",
              { title, message: error.message },
            )
          : t(
              "{title} created, but its label could not be made: unknown error. Add one from the record.",
              { title },
            ),
        "warning",
      );
      return true;
    }
    if (!label || disposed) return true;
    const printable = {
      title,
      human_code: label.human_code,
      payload: label.payload,
    };
    const policy = await api<PrintingPolicy>("/printing-policy").catch(
      () => null,
    );
    const queued = policy?.on_label_create === "queue";
    const message = queued
      ? t(
          "{title} created; its label {humanCode} is on its way to the phone printer.",
          { title, humanCode: label.human_code },
        )
      : t("{title} created with label {humanCode}.", {
          title,
          humanCode: label.human_code,
        });
    notify(
      substitution ? `${message} ${substitution}` : message,
      substitution ? "warning" : "positive",
      9000,
      {
        label: queued ? t("Print here") : t("Print label"),
        run: () => {
          if (!printLabel(printable))
            notify(t("Allow pop-ups for Pandary to print labels."), "warning");
        },
      },
    );
    return true;
  }
  async function openManage(): Promise<void> {
    if (writeBusy) return;
    manageOpen = true;
    const owner = managedRead + 1;
    const loaded = await loadManaged();
    if (!disposed && owner === managedRead && !loaded) manageOpen = false;
  }
  function openTypeEditor(value: ManagedNodeKind | null = null): void {
    if (writeBusy || managingLoading) return;
    editingKind = value;
    typeDraft = typeDraftFor(value);
    typeDialogOpen = true;
  }
  async function saveType(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (disposed || writeBusy) return;
    const target = editingKind;
    const payload = typePayload(typeDraft);
    const stableKey = typeDraft.stableKey.trim();
    typeSaving = true;
    managedRead++;
    kindRead++;
    try {
      const saved = target
        ? await api<ManagedNodeKind>(`/nodes/kinds/${target.id}`, {
            method: "PATCH",
            json: { expected_version: target.version, ...payload },
          })
        : await api<ManagedNodeKind>("/nodes/kinds", {
            method: "POST",
            json: { stable_key: stableKey, ...payload },
          });
      if (disposed) return;
      managedKinds = target
        ? managedKinds.map((value) => (value.id === saved.id ? saved : value))
        : [...managedKinds, saved];
      notify(
        target
          ? t("{name} updated.", { name: saved.display_name })
          : t("{name} created.", { name: saved.display_name }),
        "positive",
      );
      try {
        await refreshActiveKinds();
      } catch (error) {
        if (!disposed)
          notify(
            error instanceof Error
              ? t("Type saved, but active types could not refresh: {message}", {
                  message: error.message,
                })
              : t(
                  "Type saved, but active types could not refresh: unknown error",
                ),
            "warning",
          );
      }
      if (!disposed) {
        typeDialogOpen = false;
        editingKind = null;
      }
    } catch (error) {
      if (disposed) return;
      if (error instanceof ApiError && error.status === 409 && target) {
        const loaded = await loadManaged();
        if (disposed) return;
        const refreshed = loaded
          ? managedKinds.find((value) => value.id === target.id)
          : null;
        if (refreshed) editingKind = refreshed;
        notify(
          refreshed
            ? t(
                "Place type changed elsewhere. Review your draft before saving again.",
              )
            : t("Place type changed elsewhere and could not be refreshed."),
          "warning",
        );
      } else
        notify(
          error instanceof Error
            ? error.message
            : t("Could not save place type"),
          "danger",
        );
    } finally {
      if (!disposed) typeSaving = false;
    }
  }
  async function changeLifecycle(value: ManagedNodeKind): Promise<void> {
    if (disposed || writeBusy) return;
    typeActionId = value.id;
    managedRead++;
    kindRead++;
    const action = value.archived_at ? "restore" : "archive";
    try {
      const saved = await api<ManagedNodeKind>(
        `/nodes/kinds/${value.id}/${action}`,
        { method: "POST", json: { expected_version: value.version } },
      );
      if (disposed) return;
      managedKinds = managedKinds.map((candidate) =>
        candidate.id === saved.id ? saved : candidate,
      );
      notify(
        action === "archive"
          ? t("{name} archived.", { name: saved.display_name })
          : t("{name} restored.", { name: saved.display_name }),
        "positive",
      );
      try {
        await refreshActiveKinds();
      } catch (error) {
        if (!disposed) {
          const message = error instanceof Error ? error.message : null;
          notify(
            action === "archive"
              ? message
                ? t(
                    "Type archived, but active types could not refresh: {message}",
                    { message },
                  )
                : t(
                    "Type archived, but active types could not refresh: unknown error",
                  )
              : message
                ? t(
                    "Type restored, but active types could not refresh: {message}",
                    { message },
                  )
                : t(
                    "Type restored, but active types could not refresh: unknown error",
                  ),
            "warning",
          );
        }
      }
    } catch (error) {
      if (disposed) return;
      notify(
        error instanceof Error
          ? error.message
          : action === "archive"
            ? t("Could not archive place type")
            : t("Could not restore place type"),
        "danger",
      );
      await loadManaged();
    } finally {
      if (!disposed) typeActionId = null;
    }
  }
  function iconFor(key: string | null): typeof Box {
    return (key && knownIcons[key]) || Box;
  }
</script>

<div class="places-views" role="tablist" aria-label={t("Places views")}>
  <button
    class:active={activeView === "locations"}
    class="view-tab"
    type="button"
    role="tab"
    id="locations-tab"
    aria-controls="locations-view"
    aria-selected={activeView === "locations"}
    disabled={writeBusy}
    onclick={() => showView("locations")}
    ><MapPin size={16} /> {t("Locations")}</button
  >
  <button
    class:active={activeView === "collections"}
    class="view-tab"
    type="button"
    role="tab"
    id="collections-tab"
    aria-controls="collections-view"
    aria-selected={activeView === "collections"}
    disabled={writeBusy}
    onclick={() => showView("collections")}
    ><Shapes size={16} /> {t("Collections")}</button
  >
</div>

{#if activeView === "locations"}
  <PageHeader title={t("Places")}>
    <a class="button" href={resolve("/loans")}
      ><HandHelping size={17} /> {t("Lent out")}</a
    >
    <a class="button" href={resolve("/shopping")}
      ><ShoppingCart size={17} /> {t("Shopping list")}</a
    >
    <a class="button" href={resolve("/values")}
      ><Coins size={17} /> {t("Values")}</a
    >
    {#if canManageTypes}
      <button
        class="button"
        type="button"
        aria-label={t("Manage place types")}
        disabled={writeBusy}
        onclick={openManage}
        ><SlidersHorizontal size={17} /> {t("Place types")}</button
      >
    {/if}
    <button
      class="button primary icon-only"
      type="button"
      aria-label={t("Add a place")}
      title={t("Add a place")}
      disabled={writeBusy || !defaultKindKey}
      onclick={() => openCreate()}><Plus size={19} /></button
    >
  </PageHeader>
{:else}
  <PageHeader title={t("Collections")}>
    <a class="button" href={resolve("/values?by=collection")}
      ><Coins size={17} /> {t("Values")}</a
    >
    <button
      class="button primary icon-only"
      type="button"
      aria-label={t("Add collection")}
      title={t("Add collection")}
      disabled={writeBusy}
      onclick={() => openCollectionEditor()}><Plus size={19} /></button
    >
  </PageHeader>
{/if}

{#if activeView === "locations"}
  <div
    id="locations-view"
    class="split-grid"
    role="tabpanel"
    aria-labelledby="locations-tab"
  >
    <section class="card place-tree-card">
      <div class="card-header">
        <div>
          <h2>{t("Your places")}</h2>
        </div>
        <span class="status-pill"
          >{t("{count, plural, one {# location} other {# locations}}", {
            count: tree.nodes.length,
          })}</span
        >
      </div>
      {#if loading}
        <div class="places-loading">
          <LoaderCircle class="spin" size={22} />
          {t("Loading hierarchy…")}
        </div>
      {:else if flattened.length === 0}
        <div class="empty-state place-empty">
          <div class="empty-state-copy">
            <span class="empty-state-icon"><Warehouse size={24} /></span>
            <h2>{t("Start broad")}</h2>
            <p>
              {t(
                "Create “Home” or “Garage.” A loose item can live there until a better location exists.",
              )}
            </p>
            <button
              class="button"
              type="button"
              disabled={writeBusy || !defaultKindKey}
              onclick={() => openCreate()}
              ><Plus size={17} /> {t("Create the first place")}</button
            >
          </div>
        </div>
      {:else}
        <div class="tree-list">
          {#each flattened as location (location.id)}
            {@const Icon = iconFor(location.kind.icon)}
            <div class="tree-row" style={`--depth: ${location.depth}`}>
              <span class="tree-guide"></span>
              <a
                class="tree-link"
                href={resolve("/catalogue/[id]", { id: location.id })}
              >
                <span class="row-icon"
                  >{#if location.representative_media_id}<img
                      class="row-cover"
                      src={mediaUrl(
                        location.representative_media_id,
                        "thumbnail",
                      )}
                      alt=""
                      loading="lazy"
                      decoding="async"
                    />{:else}<Icon size={18} />{/if}</span
                >
                <span class="row-copy">
                  <strong
                    >{recordTitle(
                      location.name,
                      location.kind.display_name,
                    )}{#if location.code}<span class="place-code"
                        >{formatCode(location.code)}</span
                      >{/if}</strong
                  >
                  <small
                    >{t(
                      "{kind} · {directChildCount, plural, one {# direct record} other {# direct records}}",
                      {
                        kind: kindName(location.kind.display_name),
                        directChildCount: location.direct_child_count,
                      },
                    )}</small
                  >
                </span>
                <ChevronRight size={17} class="muted" />
              </a>
              <button
                class="add-child"
                type="button"
                title={location.name
                  ? t("Add inside {name}", { name: location.name })
                  : t("Add inside this place")}
                aria-label={location.name
                  ? t("Add inside {name}", { name: location.name })
                  : t("Add inside this place")}
                disabled={writeBusy || !defaultKindKey}
                onclick={() => openCreate(undefined, location.id)}
                ><Plus size={16} /></button
              >
            </div>
          {/each}
        </div>
      {/if}
    </section>

    <aside class="card">
      <div class="card-header">
        <div>
          <h2>{t("Place types")}</h2>
          <p class="muted small-copy">
            {t("Suggestions only, never rigid rules.")}
          </p>
        </div>
      </div>
      {#if loading}
        <div class="places-loading">
          <LoaderCircle class="spin" size={20} />
          {t("Loading types…")}
        </div>
      {:else if placeKinds.length}
        {#each placeKinds as placeKind (placeKind.id)}
          {@const Icon = iconFor(placeKind.icon)}
          <button
            class="place-shape list-row"
            type="button"
            disabled={writeBusy}
            onclick={() => openCreate(placeKind.key)}
          >
            <span class="row-icon"><Icon size={19} /></span>
            <span class="row-copy"
              ><strong>{kindName(placeKind.display_name)}</strong><small
                >{typeDetail(placeKind)}</small
              ></span
            >
            <Plus size={17} class="muted" />
          </button>
        {/each}
      {:else}
        <p class="empty-types muted small-copy">
          {t(
            "No active types can act as a place. An administrator can restore or add one.",
          )}
        </p>
      {/if}
      <div class="loose-note">
        <Package size={18} />
        <div>
          <strong>{t("Loose is a real location state")}</strong>
          <p>
            {t(
              "Items with no parent stay visible and searchable. Nothing needs a box merely to be valid.",
            )}
          </p>
          <a href={resolve("/catalogue?loose=1")}
            >{t("Browse loose records")} <ChevronRight size={14} /></a
          >
        </div>
      </div>
    </aside>
  </div>
{:else}
  <div
    id="collections-view"
    class="card collection-manager"
    role="tabpanel"
    aria-labelledby="collections-tab"
  >
    <div class="card-header">
      <div>
        <h2 id="collections-heading">{t("Your collections")}</h2>
        <p class="muted small-copy">
          {t(
            "A thing can belong to several collections. Archived memberships remain visible in item history.",
          )}
        </p>
      </div>
      <span class="status-pill"
        >{t("{count, number} active", {
          count: collections.filter((collection) => !collection.archived_at)
            .length,
        })}</span
      >
    </div>
    {#if collections.length === 0}
      <div class="empty-state collection-empty">
        <div class="empty-state-copy">
          <span class="empty-state-icon"><Shapes size={24} /></span>
          <h2>{t("No collections yet")}</h2>
          <p>
            {t(
              "Create a virtual grouping for a project, trip, kit, or season. It won’t alter where anything lives.",
            )}
          </p>
          <button
            class="button"
            type="button"
            disabled={writeBusy}
            onclick={() => openCollectionEditor()}
            ><Plus size={16} /> {t("Add collection")}</button
          >
        </div>
      </div>
    {:else}
      <div class="collection-list">
        {#each collections as collection (collection.id)}
          <article
            class:archived={Boolean(collection.archived_at)}
            class="collection-row"
          >
            <span class="row-icon"><Shapes size={19} /></span>
            <span class="row-copy">
              <strong>{collection.display_name}</strong>
              <small
                >{collection.archived_at
                  ? t(
                      "History only · {memberCount, plural, one {# retained link} other {# retained links}}",
                      { memberCount: collection.member_count },
                    )
                  : t(
                      "Active · {memberCount, plural, one {# retained link} other {# retained links}}",
                      { memberCount: collection.member_count },
                    )}</small
              >
            </span>
            {#if collection.archived_at}
              <span class="status-pill collection-history-label"
                >{t("History only")}</span
              >
            {:else}
              <a
                class="button small ghost collection-filter"
                href={resolve(
                  `/catalogue?collection_id=${encodeURIComponent(collection.id)}`,
                )}>{t("Browse")}</a
              >
            {/if}
            <button
              class="icon-button"
              type="button"
              aria-label={t("Edit {name}", {
                name: collection.display_name,
              })}
              disabled={writeBusy}
              onclick={() => openCollectionEditor(collection)}
              ><Pencil size={16} /></button
            >
            <button
              class="icon-button"
              type="button"
              disabled={writeBusy}
              aria-label={collection.archived_at
                ? t("Restore {name}", { name: collection.display_name })
                : t("Archive {name}", { name: collection.display_name })}
              onclick={() => void changeCollectionLifecycle(collection)}
              >{#if collectionActionId === collection.id}<LoaderCircle
                  class="spin"
                  size={16}
                />{:else if collection.archived_at}<ArchiveRestore
                  size={16}
                />{:else}<Archive size={16} />{/if}</button
            >
          </article>
        {/each}
      </div>
    {/if}
  </div>
{/if}

{#if collectionDialogOpen}
  <Dialog
    labelledby="collection-dialog-title"
    busy={writeBusy}
    onclose={() => (collectionDialogOpen = false)}
  >
    <div class="modal card">
      <div class="card-header">
        <div>
          <p class="eyebrow">{t("Virtual collection")}</p>
          <h2 id="collection-dialog-title">
            {editingCollection ? t("Rename collection") : t("Add collection")}
          </h2>
        </div>
        <button
          class="icon-button"
          type="button"
          aria-label={t("Close")}
          disabled={writeBusy}
          onclick={() => (collectionDialogOpen = false)}><X size={18} /></button
        >
      </div>
      <form class="modal-form" onsubmit={saveCollection}>
        <label class="field"
          ><span>{t("Name")}</span><input
            class="input"
            id="collection-name"
            disabled={writeBusy}
            bind:value={collectionName}
            required
            maxlength="240"
            placeholder={t("Summer project, camera kit, gifts…")}
          /></label
        >
        <p class="muted small-copy">
          {t(
            "Collections are virtual. Saving one never changes an item’s room, shelf, or container.",
          )}
        </p>
        {#if collectionConflict}<p class="collection-conflict" role="alert">
            {collectionConflict}
          </p>{/if}
        <div class="modal-actions">
          <button
            class="button ghost"
            type="button"
            disabled={writeBusy}
            onclick={() => (collectionDialogOpen = false)}>{t("Cancel")}</button
          ><button class="button primary" type="submit" disabled={writeBusy}
            >{#if collectionSaving}<LoaderCircle class="spin" size={16} />{/if}
            {editingCollection ? t("Save name") : t("Add")}</button
          >
        </div>
      </form>
    </div>
  </Dialog>
{/if}

{#if dialogOpen}
  <Dialog
    labelledby="place-dialog-title"
    busy={writeBusy}
    onclose={() => (dialogOpen = false)}
  >
    <div class="modal card">
      <div class="card-header">
        <div>
          <p class="eyebrow">{t("New location")}</p>
          <h2 id="place-dialog-title">
            {t("Add something you can put things in")}
          </h2>
        </div>
        <button
          class="icon-button"
          type="button"
          aria-label={t("Close")}
          disabled={writeBusy}
          onclick={() => (dialogOpen = false)}><X size={18} /></button
        >
      </div>
      <form class="modal-form" onsubmit={createPlace}>
        <label class="field"
          ><span>{t("Name")}</span><input
            class="input"
            id="place-name"
            disabled={writeBusy}
            bind:value={name}
            required
            maxlength="320"
            placeholder={t("Garage, shelf by the door, blue box…")}
          /></label
        >
        <label class="field"
          ><span>{t("Code")} <small class="muted">{t("optional")}</small></span
          ><input
            class="input"
            disabled={writeBusy}
            bind:value={code}
            maxlength="40"
            autocomplete="off"
            spellcheck="false"
            placeholder={codeSettings?.auto_assign_containers === false
              ? t("None")
              : t("Automatic")}
          /></label
        >
        <label class="field"
          ><span>{t("Type")}</span><select
            class="select"
            disabled={writeBusy}
            bind:value={kind}
            >{#each placeKinds as placeKind (placeKind.id)}<option
                value={placeKind.key}>{kindName(placeKind.display_name)}</option
              >{/each}</select
          ></label
        >
        <label class="field"
          ><span>{t("Inside")}</span><select
            class="select"
            disabled={writeBusy}
            bind:value={parentId}
            ><option value="">{t("Nothing / top level")}</option
            >{#each flattened as location (location.id)}<option
                value={location.id}
                >{"— ".repeat(location.depth)}{withCode(
                  recordTitle(location.name, location.kind.display_name),
                  location.code,
                )}</option
              >{/each}</select
          ></label
        >
        <p class="muted small-copy">
          {t(
            "This is structural only. You can move it, rename it, or change its type later.",
          )}
        </p>
        <div class="modal-actions">
          <button
            class="button ghost"
            type="button"
            disabled={writeBusy}
            onclick={() => (dialogOpen = false)}>{t("Cancel")}</button
          ><button
            class="button primary"
            type="submit"
            disabled={writeBusy || !kind}
            >{#if saving}<LoaderCircle class="spin" size={16} />{/if}
            {t("Create place")}</button
          >
        </div>
      </form>
    </div>
  </Dialog>
{/if}

{#if manageOpen}
  <Dialog
    labelledby="manage-place-types-title"
    busy={writeBusy}
    onclose={() => (manageOpen = false)}
  >
    <div class="modal card type-manager" inert={typeDialogOpen}>
      <div class="card-header">
        <div>
          <p class="eyebrow">{t("Workspace vocabulary")}</p>
          <h2 id="manage-place-types-title">{t("Manage place types")}</h2>
          <p class="muted small-copy">
            {t(
              "Types describe a record; they never impose a rigid hierarchy. Existing records keep their type if a custom type is archived.",
            )}
          </p>
        </div>
        <button
          class="icon-button"
          type="button"
          aria-label={t("Close")}
          disabled={writeBusy}
          onclick={() => (manageOpen = false)}><X size={18} /></button
        >
      </div>
      <div class="type-manager-body">
        <div class="card-actions">
          <button
            class="button primary small"
            type="button"
            disabled={writeBusy || managingLoading}
            onclick={() => openTypeEditor()}
            ><Plus size={16} /> {t("Add type")}</button
          >
        </div>
        {#if managingLoading}
          <div class="places-loading">
            <LoaderCircle class="spin" size={20} />
            {t("Loading types…")}
          </div>
        {:else}
          <div class="type-list">
            {#each managedKinds as managedKind (managedKind.id)}
              {@const Icon = iconFor(managedKind.icon)}
              <article
                class:archived={Boolean(managedKind.archived_at)}
                class="type-row"
              >
                <span class="row-icon"><Icon size={18} /></span>
                <span class="row-copy"
                  ><strong>{kindName(managedKind.display_name)}</strong><small
                    >{managedKind.key} · {typeDetail(managedKind)}</small
                  ></span
                >
                {#if managedKind.is_system}<span class="status-pill"
                    >{tc("place type", "Default")}</span
                  >{:else if managedKind.archived_at}<span class="status-pill"
                    >{t("Archived")}</span
                  >{/if}
                <div class="type-actions">
                  <button
                    class="icon-button"
                    type="button"
                    aria-label={t("Edit {name}", {
                      name: kindName(managedKind.display_name),
                    })}
                    disabled={writeBusy}
                    onclick={() => openTypeEditor(managedKind)}
                    ><Pencil size={16} /></button
                  >
                  {#if !managedKind.is_system}
                    <button
                      class="icon-button"
                      type="button"
                      disabled={writeBusy}
                      aria-label={managedKind.archived_at
                        ? t("Restore {name}", {
                            name: kindName(managedKind.display_name),
                          })
                        : t("Archive {name}", {
                            name: kindName(managedKind.display_name),
                          })}
                      title={managedKind.archived_at
                        ? t("Restore this type for new records")
                        : t("Archive this type; existing records keep it")}
                      onclick={() => changeLifecycle(managedKind)}
                      >{#if typeActionId === managedKind.id}<LoaderCircle
                          class="spin"
                          size={16}
                        />{:else if managedKind.archived_at}<ArchiveRestore
                          size={16}
                        />{:else}<Archive size={16} />{/if}</button
                    >
                  {/if}
                </div>
              </article>
            {/each}
          </div>
        {/if}
      </div>
    </div>
  </Dialog>
{/if}

{#if typeDialogOpen}
  <Dialog
    labelledby="place-type-dialog-title"
    busy={writeBusy}
    onclose={() => (typeDialogOpen = false)}
  >
    <div class="modal card type-editor">
      <div class="card-header">
        <div>
          <p class="eyebrow">
            {editingKind ? t("Edit place type") : t("New place type")}
          </p>
          <h2 id="place-type-dialog-title">
            {editingKind
              ? kindName(editingKind.display_name)
              : t("Describe a useful shape")}
          </h2>
        </div>
        <button
          class="icon-button"
          type="button"
          aria-label={t("Close")}
          disabled={writeBusy}
          onclick={() => (typeDialogOpen = false)}><X size={18} /></button
        >
      </div>
      <form class="modal-form" onsubmit={saveType}>
        <label class="field"
          ><span>{t("Display name")}</span><input
            class="input"
            id="type-display-name"
            disabled={writeBusy}
            bind:value={typeDraft.displayName}
            required
            maxlength="120"
            placeholder={t("Crate, studio, tool wall…")}
          /></label
        >
        <label class="field"
          ><span>{t("Canonical key")}</span><input
            class="input"
            bind:value={typeDraft.stableKey}
            required
            maxlength="80"
            pattern="[a-z0-9][a-z0-9_\-]*"
            placeholder="tool-crate"
            disabled={writeBusy || Boolean(editingKind)}
            aria-describedby="type-key-help"
          /></label
        >
        <p id="type-key-help" class="muted small-copy">
          {t(
            "Lowercase letters, numbers, hyphens, and underscores. It is permanent so existing records and offline clients keep a stable meaning.",
          )}
        </p>
        <label class="field"
          ><span>{t("Icon")} <small class="muted">{t("optional")}</small></span
          ><select
            class="select"
            disabled={writeBusy}
            bind:value={typeDraft.icon}
            ><option value="">{t("No icon")}</option
            >{#if typeDraft.icon && !iconChoices.includes(typeDraft.icon)}<option
                value={typeDraft.icon}>{t("Unknown icon (generic box)")}</option
              >{/if}{#each iconChoices as iconName (iconName)}<option
                value={iconName}>{iconName}</option
              >{/each}</select
          ></label
        >
        <p class="muted small-copy">
          {t(
            "Choose a built-in icon for a distinct symbol. Older or API-created unknown icon names safely use the generic box.",
          )}
        </p>
        <fieldset class="type-flags" disabled={writeBusy}>
          <legend>{t("How should this type behave?")}</legend><label
            ><input type="checkbox" bind:checked={typeDraft.isStructural} />
            <span
              ><strong>{t("Acts as a place")}</strong><small
                >{t("It appears in the Places hierarchy.")}</small
              ></span
            ></label
          ><label
            ><input type="checkbox" bind:checked={typeDraft.suggestsChildren} />
            <span
              ><strong>{t("Can contain things")}</strong><small
                >{t("It is offered when adding a location.")}</small
              ></span
            ></label
          ><label
            ><input type="checkbox" bind:checked={typeDraft.usuallyPortable} />
            <span
              ><strong>{t("Usually portable")}</strong><small
                >{t("Useful for boxes, bags, and field kits.")}</small
              ></span
            ></label
          ><label
            ><input type="checkbox" bind:checked={typeDraft.labelByDefault} />
            <span
              ><strong>{t("Label by default")}</strong><small
                >{t("Useful for containers intended to be labelled.")}</small
              ></span
            ></label
          >
        </fieldset>
        <p class="muted small-copy">
          {t(
            "There are no parent-child type restrictions. The flags are useful hints, not rules.",
          )}
        </p>
        <div class="modal-actions">
          <button
            class="button ghost"
            type="button"
            disabled={writeBusy}
            onclick={() => (typeDialogOpen = false)}>{t("Cancel")}</button
          ><button class="button primary" type="submit" disabled={writeBusy}
            >{#if typeSaving}<LoaderCircle class="spin" size={16} />{/if}
            {editingKind ? t("Save type") : t("Create type")}</button
          >
        </div>
      </form>
    </div>
  </Dialog>
{/if}

<style>
  .places-views {
    display: inline-flex;
    gap: 0.25rem;
    margin-bottom: 1rem;
    padding: 0.22rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
    background: var(--raised);
  }
  .view-tab {
    display: inline-flex;
    min-height: 2.3rem;
    align-items: center;
    gap: 0.4rem;
    padding: 0 0.8rem;
    border: 0;
    border-radius: 0.55rem;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
    font-size: 0.78rem;
    font-weight: 680;
  }
  .view-tab:hover {
    color: var(--ink);
  }
  .view-tab.active {
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .collection-manager {
    overflow: hidden;
  }
  .collection-empty {
    min-height: 20rem;
  }
  .collection-list {
    padding: 0.35rem 0;
  }
  .collection-row {
    display: flex;
    min-width: 0;
    align-items: center;
    gap: 0.7rem;
    padding: 0.75rem;
    border-bottom: 1px solid var(--line);
  }
  .collection-row:last-child {
    border-bottom: 0;
  }
  .collection-row.archived {
    opacity: 0.72;
  }
  .collection-row .row-icon {
    flex: 0 0 2.4rem;
  }
  .collection-row .row-copy {
    min-width: 0;
  }
  .collection-row .row-copy strong {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .collection-filter {
    margin-left: auto;
  }
  .collection-history-label {
    margin-left: auto;
  }
  .collection-conflict {
    margin: 0;
    padding: 0.65rem 0.75rem;
    border: 1px solid color-mix(in srgb, var(--warning) 48%, var(--line));
    border-radius: 0.6rem;
    background: var(--raised);
    color: var(--warning-ink, var(--ink));
    font-size: 0.76rem;
    line-height: 1.4;
  }
  .place-tree-card {
    overflow: hidden;
  }
  .place-empty {
    min-height: 23rem;
  }
  .places-loading {
    display: flex;
    min-height: 18rem;
    align-items: center;
    justify-content: center;
    gap: 0.6rem;
    color: var(--muted);
  }
  .tree-list {
    padding: 0.4rem;
  }
  .tree-row {
    /* One indent step per level; each parent's guide runs down from the
       centre of its icon (link padding + half the icon) past its contents. */
    --indent: 1.85rem;
    --guide-x: 1.6rem;
    position: relative;
    display: flex;
    min-width: 0;
    align-items: center;
    padding-left: calc(var(--depth) * var(--indent));
  }
  .tree-guide {
    position: absolute;
    inset: 0 auto 0 0;
    width: calc(var(--depth) * var(--indent));
    background: repeating-linear-gradient(
      to right,
      transparent 0 calc(var(--guide-x) - 0.5px),
      var(--line) calc(var(--guide-x) - 0.5px) calc(var(--guide-x) + 0.5px),
      transparent calc(var(--guide-x) + 0.5px) var(--indent)
    );
    pointer-events: none;
  }
  .tree-link {
    z-index: 1;
    display: flex;
    min-width: 0;
    flex: 1;
    align-items: center;
    gap: 0.7rem;
    padding: 0.45rem 0.5rem;
    border-radius: 0.7rem;
  }
  .tree-link:hover {
    background: var(--raised);
  }
  .tree-link .row-icon {
    flex-basis: 2.2rem;
    width: 2.2rem;
    height: 2.2rem;
    overflow: hidden;
    border-radius: 0.65rem;
  }
  .row-cover {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .place-code {
    margin-left: 0.45rem;
    color: var(--muted);
    font-weight: 600;
  }
  .add-child {
    z-index: 2;
    display: grid;
    width: 2.1rem;
    height: 2.1rem;
    margin-right: 0.55rem;
    place-items: center;
    border: 1px solid transparent;
    border-radius: 0.55rem;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
    opacity: 0;
  }
  .tree-row:hover .add-child,
  .add-child:focus-visible {
    border-color: var(--line);
    background: var(--raised);
    opacity: 1;
  }
  .add-child:disabled {
    cursor: not-allowed;
  }
  /* Without hover it would be an invisible button that a tap could still hit. */
  @media (hover: none) {
    .add-child {
      opacity: 0.85;
    }
  }
  .place-shape {
    width: 100%;
    border: 0;
    background: transparent;
    color: inherit;
    cursor: pointer;
    text-align: left;
  }
  .place-shape:hover {
    background: var(--raised);
  }
  .empty-types {
    margin: 1rem;
  }
  .loose-note {
    display: flex;
    gap: 0.7rem;
    margin: 0.8rem;
    padding: 0.9rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
    background: var(--raised);
    color: var(--muted);
  }
  .loose-note > :global(svg) {
    flex: 0 0 auto;
    margin-top: 0.15rem;
  }
  .loose-note strong {
    color: var(--ink);
    font-size: 0.8rem;
  }
  .loose-note p {
    margin: 0.15rem 0 0.5rem;
    font-size: 0.72rem;
  }
  .loose-note a {
    display: inline-flex;
    align-items: center;
    color: var(--accent-ink);
    font-size: 0.72rem;
    font-weight: 650;
  }
  .modal {
    width: min(100%, 34rem);
    box-shadow: var(--shadow-md);
  }
  .modal .eyebrow {
    margin-bottom: 0.2rem;
  }
  .modal-form {
    display: grid;
    gap: 1rem;
    padding: 1.2rem;
  }
  .modal-form p {
    margin: 0;
  }
  .modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.6rem;
  }
  .type-manager {
    width: min(100%, 46rem);
    max-height: min(46rem, calc(100vh - 2rem));
    overflow: auto;
  }
  .type-manager-body {
    display: grid;
    gap: 0.8rem;
    padding: 1rem;
  }
  .type-list {
    overflow: hidden;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
  }
  .type-row {
    display: flex;
    min-width: 0;
    align-items: center;
    gap: 0.7rem;
    padding: 0.75rem;
    border-bottom: 1px solid var(--line);
  }
  .type-row:last-child {
    border-bottom: 0;
  }
  .type-row.archived {
    opacity: 0.68;
  }
  .type-actions {
    display: flex;
    gap: 0.3rem;
    margin-left: auto;
  }
  .type-editor {
    width: min(100%, 39rem);
    max-height: min(48rem, calc(100vh - 2rem));
    overflow: auto;
  }
  .type-flags {
    display: grid;
    gap: 0.65rem;
    margin: 0;
    padding: 0.9rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
  }
  .type-flags legend {
    padding: 0 0.25rem;
    color: var(--muted);
    font-size: 0.78rem;
    font-weight: 700;
  }
  .type-flags label {
    display: flex;
    gap: 0.65rem;
    align-items: flex-start;
    color: var(--ink);
  }
  .type-flags input {
    margin-top: 0.2rem;
  }
  .type-flags span {
    display: grid;
    gap: 0.1rem;
  }
  .type-flags small {
    color: var(--muted);
  }
  @media (max-width: 680px) {
    .tree-row {
      --indent: 0.85rem;
    }
    .tree-guide {
      display: none;
    }
    .add-child {
      opacity: 1;
    }
    .type-row {
      flex-wrap: wrap;
    }
    .type-row .row-copy {
      min-width: calc(100% - 3.25rem);
    }
    .type-actions {
      margin-left: auto;
    }
    .collection-row {
      flex-wrap: wrap;
    }
    .collection-row .row-copy {
      flex: 1 1 calc(100% - 3.25rem);
    }
    .collection-filter {
      margin-left: 0;
    }
  }
</style>
