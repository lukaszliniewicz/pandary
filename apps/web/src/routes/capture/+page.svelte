<script lang="ts">
  import { page } from "$app/stores";
  import Camera from "@lucide/svelte/icons/camera";
  import FileAudio from "@lucide/svelte/icons/file-audio";
  import FilePlus2 from "@lucide/svelte/icons/file-plus-2";
  import ImagePlus from "@lucide/svelte/icons/image-plus";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import MapPin from "@lucide/svelte/icons/map-pin";
  import Mic from "@lucide/svelte/icons/mic";
  import PackagePlus from "@lucide/svelte/icons/package-plus";
  import Trash2 from "@lucide/svelte/icons/trash-2";
  import WifiOff from "@lucide/svelte/icons/wifi-off";
  import X from "@lucide/svelte/icons/x";
  import { onMount } from "svelte";
  import { api } from "$lib/api/client";
  import { newUuid } from "$lib/browserCrypto";
  import type { LocationNode, LocationTree } from "$lib/api/types";
  import { flattenCaptureLocations } from "$lib/capture";
  import { CaptureRecorder } from "$lib/captureRecorder";
  import PageHeader from "$lib/components/PageHeader.svelte";
  import IsbnField from "$lib/components/IsbnField.svelte";
  import { enqueueCapture, captureQueueState } from "$lib/offline/captureQueue";
  import FailedCaptures from "$lib/components/capture/FailedCaptures.svelte";
  import { authState } from "$lib/stores/auth";
  import { sessionIdentity } from "$lib/sessionScope";
  import { notify } from "$lib/stores/toasts";
  import { recordTitle } from "$lib/recordTitle";
  import { locale, t } from "$lib/i18n";

  interface SelectedFile {
    id: string;
    file: File;
    preview: string | null;
  }

  type ProcessingTiming = "now" | "later";

  const PROCESSING_TIMING_STORAGE_KEY = "pandary-capture-processing-timing";
  const MAX_CAPTURE_FILE_BYTES = 64 * 1024 * 1024;

  let destination = $state("");
  let note = $state("");
  let isRequest = $state(false);
  let provisionalName = $state("");
  let barcode = $state("");
  let requestedIsbn = "";
  let quantity = $state<string | number | undefined>("");
  let nodeKind = $state("item");
  let containerKind = $state("box");
  let inputMode = $state<"photos" | "voice" | "files">("photos");
  let files: SelectedFile[] = $state([]);
  let locations: LocationNode[] = $state([]);
  let processingTiming = $state<ProcessingTiming>("now");
  let loadingOptions = $state(true);
  let saving = $state(false);
  let recordingPhase = $state<"idle" | "acquiring" | "recording" | "finishing">(
    "idle",
  );
  let identity = $state<string | null>(null);
  let generation = 0;
  let mounted = false;
  let optionsRead = 0;
  let recordingOwner: CaptureRecorder | null = null;
  let requestedDestination: string | null = null;
  let initialKind = "item";
  let initialInput: "photos" | "voice" | "files" = "photos";
  const recording = $derived(recordingPhase === "recording");
  const editingLocked = $derived(saving || !identity);
  const flattenedLocations = $derived(flattenCaptureLocations(locations));

  function current(g: number, id: string | null): boolean {
    return mounted && !!id && generation === g && identity === id;
  }
  function clearEvidence(): void {
    const previous = files;
    files = [];
    previous.forEach(
      (entry) => entry.preview && URL.revokeObjectURL(entry.preview),
    );
  }
  function resetDraft(): void {
    clearEvidence();
    provisionalName = "";
    note = "";
    isRequest = false;
    // From "Add this book" in Find, for the first draft only.
    barcode = requestedIsbn;
    requestedIsbn = "";
    quantity = "";
    destination = "";
    nodeKind = initialKind;
    containerKind = "box";
    inputMode = initialInput;
  }
  onMount(() => {
    mounted = true;
    const mode = $page.url.searchParams.get("mode");
    initialKind = mode === "book" || mode === "container" ? mode : "item";
    initialInput =
      $page.url.searchParams.get("input") === "voice" ? "voice" : "photos";
    requestedDestination = $page.url.searchParams.get("destination");
    requestedIsbn = $page.url.searchParams.get("isbn")?.slice(0, 32) ?? "";
    try {
      const savedTiming = localStorage.getItem(PROCESSING_TIMING_STORAGE_KEY);
      if (savedTiming === "now" || savedTiming === "later")
        processingTiming = savedTiming;
    } catch {
      /* Storage is an optional preference. */
    }
    const unsubscribe = authState.subscribe((state) => {
      const next = sessionIdentity(state);
      if (next === identity) return;
      identity = next;
      generation += 1;
      optionsRead += 1;
      recordingOwner?.dispose();
      recordingOwner = null;
      recordingPhase = "idle";
      saving = false;
      loadingOptions = false;
      locations = [];
      resetDraft();
      if (state.status === "authenticated")
        void loadOptions(generation, next, state.session.workspace_id);
    });
    const paste = (event: ClipboardEvent) => {
      const pasted = Array.from(event.clipboardData?.files ?? []).filter(
        (file) => file.type.startsWith("image/"),
      );
      if (pasted.length) addFiles(pasted);
    };
    window.addEventListener("paste", paste);
    return () => {
      mounted = false;
      generation += 1;
      optionsRead += 1;
      unsubscribe();
      window.removeEventListener("paste", paste);
      recordingOwner?.dispose();
      recordingOwner = null;
      clearEvidence();
    };
  });

  async function loadOptions(
    g: number,
    id: string | null,
    workspace: string,
  ): Promise<void> {
    const read = ++optionsRead;
    loadingOptions = true;
    try {
      const tree = await api<LocationTree>("/locations/tree", {
        headers: { "X-Pandary-Workspace-Id": workspace },
      });
      if (!current(g, id) || optionsRead !== read) return;
      locations = tree.nodes;
      let saved: string | null = null;
      try {
        saved =
          localStorage.getItem(`pandary-last-destination:${workspace}`) ??
          localStorage.getItem("pandary-last-destination");
      } catch {
        /* Optional preference. */
      }
      const candidate = requestedDestination ?? saved ?? "";
      if (!saving)
        destination = locations.some((location) => location.id === candidate)
          ? candidate
          : "";
    } catch (error) {
      if (current(g, id) && optionsRead === read)
        notify(
          error instanceof Error
            ? error.message
            : t("Could not load capture options"),
          "warning",
        );
    } finally {
      if (current(g, id) && optionsRead === read) loadingOptions = false;
    }
  }

  /** Adds what it can and returns how many files it added. */
  function addFiles(incoming: File[] | FileList): number {
    if (!mounted || editingLocked) return 0;
    const supported = new Set([
      "image/jpeg",
      "image/png",
      "image/webp",
      "image/avif",
      "image/heic",
      "image/heif",
      "audio/mpeg",
      "audio/mp4",
      "audio/ogg",
      "audio/wav",
      "audio/webm",
      "audio/flac",
      "audio/3gpp",
      "application/pdf",
      "text/plain",
    ]);
    const incomingFiles = Array.from(incoming);
    const allowed = incomingFiles.filter((file) =>
      supported.has(file.type.split(";", 1)[0] ?? file.type),
    );
    if (allowed.length !== incomingFiles.length)
      notify(
        t("Some files use a format Pandary does not accept yet."),
        "warning",
      );
    const oversized = allowed.filter(
      (file) => file.size > MAX_CAPTURE_FILE_BYTES,
    );
    const accepted = allowed.filter(
      (file) => file.size <= MAX_CAPTURE_FILE_BYTES,
    );
    if (oversized.length)
      notify(
        oversized.length === 1
          ? t("{name} is larger than the 64 MiB capture limit.", {
              name: oversized[0]!.name,
            })
          : t("{names} are larger than the 64 MiB capture limit.", {
              names: oversized.map((file) => file.name).join(", "),
            }),
        "warning",
      );
    const added = accepted.slice(0, Math.max(0, 32 - files.length));
    files = [
      ...files,
      ...added.map((file) => ({
        id: newUuid(),
        file: file.type.includes(";")
          ? new File([file], file.name, {
              type: file.type.split(";", 1)[0],
              lastModified: file.lastModified,
            })
          : file,
        preview: file.type.startsWith("image/")
          ? URL.createObjectURL(file)
          : null,
      })),
    ];
    return added.length;
  }
  function removeFile(id: string): void {
    if (editingLocked) return;
    const selected = files.find((file) => file.id === id);
    if (selected?.preview) URL.revokeObjectURL(selected.preview);
    files = files.filter((file) => file.id !== id);
  }
  function selectProcessingTiming(timing: ProcessingTiming): void {
    if (editingLocked) return;
    processingTiming = timing;
    try {
      localStorage.setItem(PROCESSING_TIMING_STORAGE_KEY, timing);
    } catch {
      /* Optional preference. */
    }
  }

  async function toggleRecording(): Promise<void> {
    if (editingLocked) return;
    if (recordingPhase === "recording" && recordingOwner) {
      recordingPhase = "finishing";
      recordingOwner.stop();
      return;
    }
    if (recordingPhase !== "idle") return;
    const g = generation,
      id = identity;
    const owner = new CaptureRecorder((outcome) => {
      if (!current(g, id) || recordingOwner !== owner) return;
      recordingOwner = null;
      recordingPhase = "idle";
      if ("file" in outcome) {
        if (addFiles([outcome.file]) && outcome.stoppedByLimit)
          notify(
            t("Recording stopped at its 20-minute limit; the note is saved."),
            "warning",
          );
      } else notify(outcome.error, "warning");
    });
    recordingOwner = owner;
    recordingPhase = "acquiring";
    const started = await owner.start();
    if (current(g, id) && recordingOwner === owner) {
      if (started) recordingPhase = "recording";
      else {
        recordingOwner = null;
        recordingPhase = "idle";
      }
    }
  }

  async function submit(): Promise<void> {
    if (
      editingLocked ||
      recordingPhase !== "idle" ||
      $authState.status !== "authenticated"
    )
      return;
    if (
      !note.trim() &&
      !provisionalName.trim() &&
      !barcode.trim() &&
      files.length === 0
    ) {
      notify(
        t(
          "Add a photograph, spoken note, name, barcode, or rough description.",
        ),
        "warning",
      );
      return;
    }
    if (
      isRequest &&
      !note.trim() &&
      !files.some(({ file }) => file.type.startsWith("audio/"))
    ) {
      notify(t("Say or write what you want done."), "warning");
      return;
    }
    const quantityText = String(quantity ?? "").trim();
    const declaredQuantity = quantityText ? Number(quantityText) : null;
    if (
      declaredQuantity !== null &&
      (!Number.isInteger(declaredQuantity) ||
        declaredQuantity < 1 ||
        declaredQuantity > 1_000_000)
    ) {
      notify(
        t("Physical units must be a whole number between 1 and 1,000,000."),
        "warning",
      );
      return;
    }
    const g = generation,
      id = identity;
    const selectedProcessingTiming = processingTiming;
    const workspace = $authState.session.workspace_id;
    const selectedDestination = destination;
    const request = {
      workspaceId: workspace,
      destinationNodeId: selectedDestination || null,
      nodeKindKey: nodeKind === "container" ? containerKind : nodeKind,
      provisionalName: provisionalName.trim() || null,
      note: note.trim() || null,
      barcodeValue: barcode.trim() || null,
      quantity: nodeKind === "container" ? null : declaredQuantity,
      processingIntent:
        selectedProcessingTiming === "now" && !isRequest
          ? ("default" as const)
          : ("none" as const),
      isRequest,
      processingProfileRevisionId: null,
      files: files.map((entry) => entry.file),
    };
    saving = true;
    try {
      await enqueueCapture(request);
      if (!current(g, id)) return;
      if (selectedDestination) {
        try {
          localStorage.setItem(
            `pandary-last-destination:${workspace}`,
            selectedDestination,
          );
        } catch {
          /* Local commit remains successful. */
        }
      }
      clearEvidence();
      provisionalName = "";
      note = "";
      barcode = "";
      quantity = "";
      isRequest = false;
      notify(
        request.isRequest
          ? t("Saved. When your assistant has a plan, it is in Review.")
          : selectedProcessingTiming === "now"
            ? t("Saved. Your workspace default will be used if configured.")
            : t("Saved without AI. You can process it later."),
        "positive",
      );
    } catch (error) {
      if (current(g, id))
        notify(
          error instanceof Error
            ? error.message
            : t("Could not save the capture locally"),
          "danger",
        );
    } finally {
      if (current(g, id)) saving = false;
    }
  }
  function drop(event: DragEvent): void {
    event.preventDefault();
    if (event.dataTransfer?.files) addFiles(event.dataTransfer.files);
  }

  // A refused capture carries its own reason in the list below the header.
  const queueProblem = $derived(
    $captureQueueState.failures.some(
      (capture) => capture.lastError === $captureQueueState.lastError,
    )
      ? null
      : $captureQueueState.lastError,
  );
</script>

<PageHeader title={t("Capture")}>
  {#if $captureQueueState.queued > 0}
    <span
      class:warning={$captureQueueState.failed > 0}
      class="status-pill accent"
    >
      {#if !$captureQueueState.draining}<WifiOff size={14} />{/if}
      {$captureQueueState.draining ? t("Sending") : t("Local queue")} · {$captureQueueState.queued}
    </span>
  {/if}
  {#if queueProblem}<p class="muted small-copy" role="alert">
      {queueProblem}
    </p>{/if}
</PageHeader>

<FailedCaptures />

<div class="split-grid">
  <section class="card capture-workspace">
    <div class="capture-toolbar">
      <div class="segmented" role="group" aria-label={t("Evidence mode")}>
        <button
          aria-pressed={inputMode === "photos"}
          class:active={inputMode === "photos"}
          type="button"
          disabled={editingLocked}
          onclick={() => {
            if (!editingLocked) inputMode = "photos";
          }}><Camera size={15} /> {t("Photos")}</button
        >
        <button
          aria-pressed={inputMode === "voice"}
          class:active={inputMode === "voice"}
          type="button"
          disabled={editingLocked}
          onclick={() => {
            if (!editingLocked) inputMode = "voice";
          }}><Mic size={15} /> {t("Voice")}</button
        >
        <button
          aria-pressed={inputMode === "files"}
          class:active={inputMode === "files"}
          type="button"
          disabled={editingLocked}
          onclick={() => {
            if (!editingLocked) inputMode = "files";
          }}><FileAudio size={15} /> {t("Files")}</button
        >
      </div>
    </div>

    {#if inputMode === "voice"}
      <div class:recording class="voice-zone">
        <button
          class="record-button"
          type="button"
          aria-pressed={recording}
          aria-label={recording
            ? t("Finish spoken note")
            : t("Record a spoken note")}
          disabled={editingLocked ||
            recordingPhase === "acquiring" ||
            recordingPhase === "finishing"}
          onclick={toggleRecording}><Mic size={28} /></button
        >
        <strong
          >{recording
            ? t("Recording…")
            : recordingPhase === "acquiring"
              ? t("Waiting for microphone…")
              : recordingPhase === "finishing"
                ? t("Finishing recording…")
                : t("Record a spoken note")}</strong
        >
        <span
          >{recording
            ? t(
                "Tap once more to finish. The recording stays on this device until uploaded.",
              )
            : t(
                "Describe the object naturally; uncertainty is useful evidence too.",
              )}</span
        >
      </div>
    {:else}
      <label
        class="drop-zone"
        ondragover={(event) => event.preventDefault()}
        ondrop={drop}
      >
        <input
          class="visually-hidden"
          aria-label={t("Choose evidence files")}
          disabled={editingLocked}
          type="file"
          accept={inputMode === "photos"
            ? "image/*"
            : "image/*,audio/*,application/pdf,text/plain"}
          capture={inputMode === "photos" ? "environment" : undefined}
          multiple
          onchange={(event) =>
            event.currentTarget.files && addFiles(event.currentTarget.files)}
        />
        <span class="drop-icon"
          >{#if inputMode === "photos"}<ImagePlus size={27} />{:else}<FilePlus2
              size={27}
            />{/if}</span
        >
        <strong
          >{inputMode === "photos"
            ? t("Take or drop photographs")
            : t("Drop evidence files here")}</strong
        >
        <span
          >{inputMode === "photos"
            ? t(
                "Use this device’s camera, paste an image, or choose several views.",
              )
            : t("Images, audio, PDF, and plain text are accepted.")}</span
        >
        <span class="button small"
          >{inputMode === "photos"
            ? t("Choose photos")
            : t("Choose files")}</span
        >
      </label>
    {/if}

    {#if files.length}
      <div class="evidence-list" aria-label={t("Selected evidence")}>
        {#each files as selected (selected.id)}
          <article class="evidence-item">
            {#if selected.preview}<img
                src={selected.preview}
                alt={t("Selected evidence preview")}
              />{:else}<span class="file-icon"><FileAudio size={18} /></span
              >{/if}
            <span
              ><strong>{selected.file.name}</strong><small
                >{selected.file.type
                  ? t("{type} · {size} MB", {
                      type: selected.file.type,
                      size: (selected.file.size / 1024 / 1024).toLocaleString(
                        locale(),
                        {
                          minimumFractionDigits: 1,
                          maximumFractionDigits: 1,
                        },
                      ),
                    })
                  : t("Unknown type · {size} MB", {
                      size: (selected.file.size / 1024 / 1024).toLocaleString(
                        locale(),
                        {
                          minimumFractionDigits: 1,
                          maximumFractionDigits: 1,
                        },
                      ),
                    })}</small
              ></span
            >
            <button
              type="button"
              aria-label={t("Remove {name}", { name: selected.file.name })}
              disabled={editingLocked}
              onclick={() => removeFile(selected.id)}><X size={16} /></button
            >
          </article>
        {/each}
        <button
          class="button ghost small clear-files"
          disabled={editingLocked}
          type="button"
          onclick={() => files.forEach((entry) => removeFile(entry.id))}
          ><Trash2 size={15} /> {t("Clear evidence")}</button
        >
      </div>
    {/if}

    <div class="note-grid">
      <label class="field" for="capture-name"
        ><span>{t("Short name")} <small>{t("optional")}</small></span><input
          class="input"
          id="capture-name"
          bind:value={provisionalName}
          disabled={editingLocked}
          placeholder={t("Old red wrench")}
          maxlength="320"
        /></label
      >
      <label class="field note-field" for="capture-note"
        ><span>{t("What do you know?")}</span><textarea
          class="textarea"
          id="capture-note"
          bind:value={note}
          disabled={editingLocked}
          placeholder={isRequest
            ? t(
                "A temperature sensor: an ESP32, a DHT and a pressure sensor. Find them, take them out and put it in the living room.",
              )
            : t("A wrench, don’t know what type. Please classify it.")}
        ></textarea></label
      >
      <label class="request-switch"
        ><input
          type="checkbox"
          bind:checked={isRequest}
          disabled={editingLocked}
        /><span
          >{t("This is a request")}<small
            >{t(
              "What you say or write is something to do. An assistant connected under Settings prepares it, and nothing changes until you have read its plan.",
            )}</small
          ></span
        ></label
      >
      {#if nodeKind === "book"}<IsbnField
          id="barcode"
          label={t("ISBN or barcode")}
          optional
          disabled={editingLocked}
          bind:value={barcode}
        />{/if}
    </div>
  </section>

  <aside class="card capture-details">
    <div class="card-header">
      <div>
        <h2>{t("Put it somewhere")}</h2>
        <p class="muted small-copy">
          {t("Broad and imperfect is completely valid.")}
        </p>
      </div>
      <MapPin size={19} class="muted" />
    </div>
    <div class="details-form">
      <label class="field" for="destination"
        ><span>{t("Destination")}</span><select
          class="select"
          id="destination"
          bind:value={destination}
          disabled={loadingOptions || editingLocked}
          ><option value="">{t("Loose / unassigned")}</option
          >{#each flattenedLocations as location (location.id)}<option
              value={location.id}
              >{"— ".repeat(location.depth)}{recordTitle(
                location.name,
                location.kind.display_name,
              )}</option
            >{/each}</select
        ></label
      >
      <label class="field" for="capture-kind"
        ><span>{t("Create as")}</span><select
          class="select"
          id="capture-kind"
          bind:value={nodeKind}
          disabled={editingLocked}
          ><option value="item">{t("Thing or automatic document")}</option
          ><option value="book">{t("Book")}</option><option value="document"
            >{t("Document")}</option
          ><option value="container">{t("Container or place")}</option></select
        ></label
      >
      {#if nodeKind === "container"}<label class="field" for="container-kind"
          ><span>{t("Container shape")}</span><select
            class="select"
            id="container-kind"
            bind:value={containerKind}
            disabled={editingLocked}
            ><option value="box">{t("Box")}</option><option value="shelf"
              >{t("Shelf")}</option
            ><option value="cabinet">{t("Cabinet")}</option><option
              value="drawer">{t("Drawer")}</option
            ><option value="room">{t("Room")}</option><option value="place"
              >{t("Place")}</option
            ></select
          ></label
        >{/if}
      {#if nodeKind !== "container"}
        <label class="field quantity-field" for="capture-quantity">
          <span>{t("Physical units")} <small>{t("optional")}</small></span>
          <input
            class="input"
            id="capture-quantity"
            bind:value={quantity}
            disabled={editingLocked}
            type="number"
            inputmode="numeric"
            min="1"
            max="1000000"
            step="1"
            placeholder={t("Let AI count")}
          />
          <small
            >{t(
              "Several photos are treated as views of this one record—not extra units. Leave blank for AI to suggest a clearly visible or spoken count.",
            )}</small
          >
        </label>
      {/if}
      {#if !isRequest}<fieldset class="field processing-timing">
          <legend id="processing-timing-label">{t("Processing timing")}</legend>
          <div
            class="segmented"
            role="group"
            aria-labelledby="processing-timing-label"
            aria-describedby="processing-timing-help"
          >
            <button
              aria-pressed={processingTiming === "now"}
              class:active={processingTiming === "now"}
              type="button"
              disabled={editingLocked}
              onclick={() => selectProcessingTiming("now")}>{t("Now")}</button
            >
            <button
              aria-pressed={processingTiming === "later"}
              class:active={processingTiming === "later"}
              type="button"
              disabled={editingLocked}
              onclick={() => selectProcessingTiming("later")}
              >{t("Later")}</button
            >
          </div>
          <small id="processing-timing-help"
            >{t(
              "Now uses your workspace capture default when one is configured. Later saves without AI.",
            )}</small
          >
        </fieldset>{/if}
      <button
        class="button primary capture-submit"
        type="button"
        disabled={editingLocked || recordingPhase !== "idle"}
        onclick={submit}
        >{#if saving}<LoaderCircle class="spin" size={18} />{:else}<PackagePlus
            size={18}
          />{/if}
        {isRequest
          ? t("Save request")
          : processingTiming === "now"
            ? t("Save with default")
            : t("Save for later")}</button
      >
      <p class="save-hint">
        {t("The destination remains selected for the next object.")}
      </p>
    </div>
  </aside>
</div>

<style>
  .capture-workspace {
    padding: 1rem;
  }
  .capture-toolbar {
    display: flex;
    align-items: center;
    gap: 1rem;
    margin-bottom: 1rem;
  }
  .drop-zone,
  .voice-zone {
    display: grid;
    min-height: 17rem;
    padding: 2rem;
    place-items: center;
    align-content: center;
    gap: 0.45rem;
    border: 1.5px dashed var(--line-strong);
    border-radius: 0.9rem;
    background:
      radial-gradient(circle at 50% 0%, var(--accent-wash), transparent 48%),
      var(--raised);
    color: var(--muted);
    text-align: center;
  }
  .drop-zone {
    cursor: pointer;
  }
  .drop-zone:hover {
    border-color: var(--accent);
  }
  .drop-zone strong,
  .voice-zone strong {
    color: var(--ink);
    font-size: 1rem;
  }
  .drop-zone > span:not(.drop-icon, .button),
  .voice-zone > span {
    max-width: 28rem;
    font-size: 0.83rem;
  }
  .drop-icon {
    display: grid;
    width: 3.4rem;
    height: 3.4rem;
    margin-bottom: 0.35rem;
    place-items: center;
    border-radius: 1rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .drop-zone .button {
    margin-top: 0.8rem;
  }
  .record-button {
    display: grid;
    width: 5rem;
    height: 5rem;
    margin-bottom: 0.55rem;
    place-items: center;
    border: 0;
    border-radius: 50%;
    background: var(--accent-action);
    box-shadow: 0 0 0 0.7rem var(--accent-wash);
    color: white;
    cursor: pointer;
  }
  .voice-zone.recording {
    border-color: var(--danger);
    background:
      radial-gradient(circle at 50% 0%, var(--danger-wash), transparent 52%),
      var(--raised);
  }
  .voice-zone.recording .record-button {
    background: var(--danger);
    box-shadow: 0 0 0 0.7rem var(--danger-wash);
    animation: pulse 1.4s ease-in-out infinite;
  }
  .evidence-list {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(13rem, 1fr));
    gap: 0.55rem;
    margin-top: 0.8rem;
  }
  .evidence-item {
    display: flex;
    min-width: 0;
    align-items: center;
    gap: 0.55rem;
    padding: 0.5rem;
    border: 1px solid var(--line);
    border-radius: 0.7rem;
    background: var(--raised);
  }
  .evidence-item img,
  .file-icon {
    display: grid;
    flex: 0 0 2.7rem;
    width: 2.7rem;
    height: 2.7rem;
    place-items: center;
    border-radius: 0.5rem;
    background: var(--accent-wash);
    color: var(--accent);
    object-fit: cover;
  }
  .evidence-item > span:nth-child(2) {
    display: grid;
    min-width: 0;
    flex: 1;
  }
  .evidence-item strong,
  .evidence-item small {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .evidence-item strong {
    font-size: 0.75rem;
  }
  .evidence-item small {
    color: var(--muted);
    font-size: 0.65rem;
  }
  .evidence-item button {
    display: grid;
    padding: 0.25rem;
    border: 0;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
  }
  .clear-files {
    justify-self: start;
  }
  .note-grid {
    display: grid;
    grid-template-columns: minmax(12rem, 0.4fr) minmax(0, 1fr);
    gap: 0.8rem;
    margin-top: 1rem;
  }
  .note-field {
    grid-row: span 2;
  }
  .note-field .textarea {
    min-height: 8.1rem;
  }
  .request-switch {
    display: flex;
    grid-column: 2;
    align-items: flex-start;
    gap: 0.6rem;
    cursor: pointer;
  }
  .request-switch small {
    display: block;
    color: var(--muted);
  }
  .details-form {
    display: grid;
    gap: 1rem;
    padding: 1.2rem;
  }
  .quantity-field > small {
    color: var(--muted);
    font-size: 0.7rem;
    line-height: 1.35;
  }
  .processing-timing {
    min-width: 0;
    margin: 0;
    padding: 0;
    border: 0;
  }
  .processing-timing legend {
    padding: 0;
  }
  .processing-timing .segmented {
    display: flex;
    width: 100%;
    margin-top: 0.35rem;
  }
  .processing-timing .segmented button {
    flex: 1;
  }
  .processing-timing > small {
    display: block;
    margin-top: 0.45rem;
    color: var(--muted);
    font-size: 0.72rem;
    line-height: 1.35;
  }
  .capture-submit {
    width: 100%;
    margin-top: 0.3rem;
  }
  .save-hint {
    margin: -0.5rem 0 0;
    color: var(--muted);
    font-size: 0.72rem;
    text-align: center;
  }
  @keyframes pulse {
    50% {
      transform: scale(1.05);
    }
  }
  @media (max-width: 680px) {
    .capture-toolbar {
      align-items: flex-start;
      flex-direction: column;
    }
    .capture-toolbar .segmented {
      width: 100%;
    }
    .capture-toolbar .segmented button {
      flex: 1;
    }
    .note-grid {
      grid-template-columns: 1fr;
    }
    .note-field {
      grid-row: auto;
    }
    .request-switch {
      grid-column: auto;
    }
  }
</style>
