<script lang="ts">
  import Dialog from "$lib/components/Dialog.svelte";
  import { imageDataOf, loadDecoder, readScan, type Scan } from "$lib/scan";
  import ImageUp from "@lucide/svelte/icons/image-up";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import { onMount, tick } from "svelte";
  import { t } from "$lib/i18n";

  interface Props {
    title: string;
    /** What to point the camera at. */
    hint: string;
    /** Where focus goes on close; defaults to whatever had it on opening. */
    returnFocus?: HTMLElement | null;
    onclose: () => void;
    /**
     * Something was read. Answer with what is wrong with it, and scanning goes
     * on; or with what to do, which includes closing this. That only runs if
     * the scanner is still open, since a lookup can outlast it.
     */
    onscan: (scan: Scan) => Promise<string | (() => void)>;
  }

  const { title, hint, returnFocus = null, onclose, onscan }: Props = $props();

  const NO_CODE = t(
    "No label or barcode found in that photo. Try a closer one.",
  );
  const NO_DECODER = t(
    "The scanner could not be loaded. Check the connection and try again.",
  );

  let video = $state<HTMLVideoElement>();
  let photoInput = $state<HTMLInputElement>();
  let camera = $state<"starting" | "on" | "off">("starting");
  let cameraProblem = $state("");
  let checking = $state(false);
  let problem = $state("");

  let closed = false;
  let stream: MediaStream | null = null;
  // Only the latest attempt to open the camera may keep it.
  let attempt = 0;
  // The code the last message was about, so it does not flicker while the
  // camera still points at it. Pointing away and back asks again.
  let refused = "";
  let refusedSeenAt = 0;
  const OUT_OF_VIEW_MS = 1500;

  const status = $derived(
    checking
      ? t("Checking…")
      : problem || (camera === "starting" ? t("Starting the camera…") : hint),
  );

  async function read(text: string): Promise<void> {
    if (closed || checking) return;
    if (text === refused && Date.now() - refusedSeenAt < OUT_OF_VIEW_MS) {
      refusedSeenAt = Date.now();
      return;
    }
    checking = true;
    problem = "";
    try {
      const answer = await onscan(readScan(text));
      if (closed) return;
      if (typeof answer === "string") {
        problem = answer;
        refused = text;
        refusedSeenAt = Date.now();
      } else {
        navigator.vibrate?.(40);
        answer();
      }
    } finally {
      checking = false;
    }
  }

  async function watch(source: HTMLVideoElement, mine: number): Promise<void> {
    let decode;
    try {
      decode = await loadDecoder();
    } catch {
      if (!closed) problem = NO_DECODER;
      return;
    }
    while (mine === attempt) {
      if (!checking && source.readyState >= source.HAVE_CURRENT_DATA) {
        const frame = imageDataOf(
          source,
          source.videoWidth,
          source.videoHeight,
        );
        const text = frame && (await decode(frame).catch(() => null));
        if (text) await read(text);
      }
      await new Promise((resolve) => setTimeout(resolve, 120));
    }
  }

  function stop(): void {
    attempt += 1;
    for (const track of stream?.getTracks() ?? []) track.stop();
    stream = null;
  }

  async function start(): Promise<void> {
    stop();
    const mine = attempt;
    if (!navigator.mediaDevices?.getUserMedia) {
      camera = "off";
      cameraProblem = window.isSecureContext
        ? t("This browser has no camera to scan with.")
        : t("Browsers only allow the camera on a secure (HTTPS) address.");
      return;
    }
    camera = "starting";
    await tick();
    try {
      const opened = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: { ideal: "environment" },
          width: { ideal: 1280 },
          height: { ideal: 960 },
        },
      });
      if (mine !== attempt || !video) {
        for (const track of opened.getTracks()) track.stop();
        return;
      }
      stream = opened;
      video.srcObject = opened;
      await video.play();
      if (mine !== attempt) return;
      camera = "on";
      void watch(video, mine);
    } catch (error) {
      if (mine !== attempt) return;
      stop();
      camera = "off";
      cameraProblem =
        error instanceof DOMException && error.name === "NotAllowedError"
          ? t(
              "Pandary may not use the camera. Allow it in the browser's site settings to scan live.",
            )
          : t(
              "The camera could not be started. Another program may be using it.",
            );
    }
  }

  async function readPhoto(file: File | undefined): Promise<void> {
    if (!file) return;
    problem = "";
    refused = "";
    let decode;
    try {
      decode = await loadDecoder();
    } catch {
      problem = NO_DECODER;
      return;
    }
    let text: string | null = null;
    try {
      const picture = await createImageBitmap(file);
      const image = imageDataOf(picture, picture.width, picture.height);
      picture.close();
      text = image && (await decode(image));
    } catch {
      /* Not a picture this browser can open; the message below fits too. */
    }
    if (closed) return;
    if (text) await read(text);
    else problem = NO_CODE;
  }

  onMount(() => {
    void start();
    return () => {
      closed = true;
      stop();
    };
  });
</script>

<svelte:document
  onvisibilitychange={() => (document.hidden ? stop() : void start())}
/>

<Dialog labelledby="scan-dialog-title" {returnFocus} onclose={() => onclose()}>
  <div class="scan-dialog card">
    <header>
      <h2 id="scan-dialog-title">{title}</h2>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close")}
        onclick={onclose}><X size={18} /></button
      >
    </header>
    <div class="scan-view" class:off={camera === "off"}>
      {#if camera === "off"}
        <p>{cameraProblem}</p>
      {:else}
        <video bind:this={video} playsinline muted></video>
        <span class="scan-frame" aria-hidden="true"></span>
      {/if}
    </div>
    <footer>
      <p class:problem role="status">
        {#if checking || camera === "starting"}<LoaderCircle
            class="spin"
            size={15}
          />{/if}
        {camera === "off" && !problem && !checking
          ? t("Take or choose a photo of the code instead.")
          : status}
      </p>
      <button
        class="button"
        class:primary={camera === "off"}
        type="button"
        disabled={checking}
        onclick={() => photoInput?.click()}
        ><ImageUp size={16} /> {t("Use a photo")}</button
      >
      <input
        bind:this={photoInput}
        type="file"
        accept="image/*"
        hidden
        aria-label={t("Photo of a label or barcode")}
        onchange={(event) => {
          void readPhoto(event.currentTarget.files?.[0]);
          event.currentTarget.value = "";
        }}
      />
    </footer>
  </div>
</Dialog>

<style>
  .scan-dialog {
    display: grid;
    width: min(100%, 30rem);
    padding: 0;
    overflow: hidden;
    box-shadow: var(--shadow-md);
  }
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    padding: 0.8rem 0.9rem 0.8rem 1.15rem;
  }
  h2 {
    margin: 0;
    font-size: 1.05rem;
  }
  .scan-view {
    position: relative;
    display: grid;
    aspect-ratio: 4 / 3;
    max-height: 60dvh;
    place-items: center;
    overflow: hidden;
    background: #14110f;
  }
  .scan-view.off {
    aspect-ratio: auto;
    padding: 2rem 1.5rem;
    border-block: 1px solid var(--line);
    background: var(--raised);
    color: var(--muted);
    text-align: center;
  }
  .scan-view.off p {
    max-width: 22rem;
    margin: 0;
  }
  video {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .scan-frame {
    position: relative;
    width: min(62%, 15rem);
    aspect-ratio: 1;
    border: 3px solid rgb(255 255 255 / 85%);
    border-radius: 1.2rem;
    box-shadow: 0 0 0 100vmax rgb(0 0 0 / 28%);
  }
  footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.8rem;
    min-height: 4.2rem;
    padding: 0.7rem 0.9rem 0.7rem 1.15rem;
  }
  footer p {
    display: flex;
    align-items: center;
    gap: 0.45rem;
    margin: 0;
    color: var(--muted);
    font-size: 0.84rem;
  }
  footer p.problem {
    color: var(--ink);
    font-weight: 600;
  }
  footer .button {
    flex-shrink: 0;
  }
</style>
