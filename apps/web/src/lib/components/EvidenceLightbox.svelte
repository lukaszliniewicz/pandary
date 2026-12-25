<script lang="ts">
  import Dialog from "$lib/components/Dialog.svelte";
  import ChevronLeft from "@lucide/svelte/icons/chevron-left";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import Minus from "@lucide/svelte/icons/minus";
  import Plus from "@lucide/svelte/icons/plus";
  import RotateCcw from "@lucide/svelte/icons/rotate-ccw";
  import X from "@lucide/svelte/icons/x";
  import { onMount, tick, untrack } from "svelte";
  import { on } from "svelte/events";
  import { SvelteMap } from "svelte/reactivity";
  import {
    anchoredTranslation,
    clamp,
    fitImage,
    translationLimits as imageTranslationLimits,
    type EvidenceLightboxImage,
  } from "$lib/evidenceLightbox";
  import { t } from "$lib/i18n";

  interface Props {
    images: EvidenceLightboxImage[];
    initialIndex?: number;
    returnFocus?: HTMLElement | null;
    onclose: () => void;
  }

  const {
    images,
    initialIndex = 0,
    returnFocus = null,
    onclose,
  }: Props = $props();
  let stage = $state<HTMLDivElement>();
  let activeImage = $state<HTMLImageElement>();
  let activeId = $state<string | null>(null);
  let fallbackIndex = $state(0);
  let disposed = false;
  let closing = false;
  let displayedId: string | undefined;
  let displayedUrl: string | undefined;
  let scale = $state(1);
  let translateX = $state(0);
  let translateY = $state(0);
  let fitWidth = $state(0);
  let fitHeight = $state(0);
  let loadFailed = $state(false);
  let loadAttempt = $state(0);
  let pan: {
    pointerId: number;
    originX: number;
    originY: number;
    startX: number;
    startY: number;
  } | null = null;
  let pinch: { distance: number; scale: number } | null = null;
  let tap: { pointerId: number; startX: number; startY: number } | null = null;
  let swipe: { pointerId: number; startX: number; startY: number } | null =
    null;
  let lastTouchTap: { at: number; x: number; y: number } | null = null;
  const pointers = new SvelteMap<number, PointerEvent>();

  const activeIndex = $derived.by(() => {
    const index = images.findIndex((image) => image.id === activeId);
    return index >= 0
      ? index
      : clamp(fallbackIndex, 0, Math.max(0, images.length - 1));
  });
  const active = $derived(images[activeIndex]);
  $effect(() => {
    const index = activeIndex;
    const image = active;
    untrack(() => {
      fallbackIndex = index;
    });
    if (image?.id === displayedId && image?.url === displayedUrl) return;
    displayedId = image?.id;
    displayedUrl = image?.url;
    untrack(() => {
      fallbackIndex = activeIndex;
      activeId = image?.id ?? null;
      resetTransform();
      fitWidth = 0;
      fitHeight = 0;
      loadFailed = false;
    });
    void tick().then(updateFit);
  });
  const canNavigate = $derived(images.length > 1);
  const zoomed = $derived(scale > 1.001);

  onMount(() => {
    fallbackIndex = clamp(initialIndex, 0, Math.max(0, images.length - 1));
    activeId = images[fallbackIndex]?.id ?? null;
    const resizeObserver =
      typeof ResizeObserver === "undefined"
        ? null
        : new ResizeObserver(updateFit);
    if (stage) resizeObserver?.observe(stage);
    // Wheel handlers must be non-passive to keep scrolling inside the preview.
    const removeWheel = stage
      ? on(stage, "wheel", handleWheel, { passive: false })
      : undefined;
    void tick().then(updateFit);
    return () => {
      disposed = true;
      resetTransform();
      resizeObserver?.disconnect();
      removeWheel?.();
    };
  });

  function updateFit(): void {
    if (
      disposed ||
      !stage ||
      !activeImage?.naturalWidth ||
      !activeImage.naturalHeight
    )
      return;
    const fitted = fitImage(
      { width: stage.clientWidth, height: stage.clientHeight },
      { width: activeImage.naturalWidth, height: activeImage.naturalHeight },
    );
    fitWidth = fitted.width;
    fitHeight = fitted.height;
    clampTranslation();
  }

  function resetTransform(): void {
    scale = 1;
    translateX = 0;
    translateY = 0;
    pan = null;
    pinch = null;
    tap = null;
    swipe = null;
    lastTouchTap = null;
    for (const pointerId of pointers.keys()) {
      if (stage?.hasPointerCapture?.(pointerId))
        stage.releasePointerCapture(pointerId);
    }
    pointers.clear();
  }

  function translationLimits(nextScale = scale): { x: number; y: number } {
    if (!stage || !activeImage) return { x: 0, y: 0 };
    return imageTranslationLimits(
      { width: stage.clientWidth, height: stage.clientHeight },
      { width: activeImage.clientWidth, height: activeImage.clientHeight },
      nextScale,
    );
  }

  function clampTranslation(nextScale = scale): void {
    const limits = translationLimits(nextScale);
    translateX = clamp(translateX, -limits.x, limits.x);
    translateY = clamp(translateY, -limits.y, limits.y);
  }

  function close(): void {
    if (closing || disposed) return;
    closing = true;
    onclose();
  }

  function selectImage(index: number): void {
    if (!images.length) return;
    fallbackIndex = ((index % images.length) + images.length) % images.length;
    activeId = images[fallbackIndex]!.id;
    resetTransform();
    fitWidth = 0;
    fitHeight = 0;
    loadFailed = false;
    void tick().then(updateFit);
  }

  function retryImage(): void {
    loadFailed = false;
    loadAttempt += 1;
    // The button that was pressed is gone; keep focus here so the arrow keys
    // still change photos.
    stage?.focus();
  }

  function zoom(nextScale: number, clientX?: number, clientY?: number): void {
    lastTouchTap = null;
    const previousScale = scale;
    const targetScale = clamp(nextScale, 1, 5);
    if (
      stage &&
      clientX !== undefined &&
      clientY !== undefined &&
      targetScale !== previousScale
    ) {
      const bounds = stage.getBoundingClientRect();
      const cursorX = clientX - bounds.left - stage.clientWidth / 2;
      const cursorY = clientY - bounds.top - stage.clientHeight / 2;
      const translation = anchoredTranslation(
        { x: translateX, y: translateY },
        { x: cursorX, y: cursorY },
        previousScale,
        targetScale,
      );
      translateX = translation.x;
      translateY = translation.y;
    }
    scale = targetScale;
    if (scale === 1) {
      translateX = 0;
      translateY = 0;
    } else {
      clampTranslation(scale);
    }
  }

  function handleWheel(event: WheelEvent): void {
    if (!event.deltaY) return;
    event.preventDefault();
    tap = null;
    zoom(
      scale * (event.deltaY < 0 ? 1.2 : 1 / 1.2),
      event.clientX,
      event.clientY,
    );
  }

  function pointerDistance(first: PointerEvent, second: PointerEvent): number {
    return Math.hypot(
      first.clientX - second.clientX,
      first.clientY - second.clientY,
    );
  }

  function handlePointerDown(event: PointerEvent): void {
    if (!stage || !active || event.button !== 0) return;
    // Overlay controls keep their native pointer and keyboard activation.
    if (event.target instanceof Element && event.target.closest("button"))
      return;
    // Keep native selection/image dragging from taking over a held gesture.
    event.preventDefault();
    stage.setPointerCapture(event.pointerId);
    pointers.set(event.pointerId, event);
    tap =
      pointers.size === 1
        ? {
            pointerId: event.pointerId,
            startX: event.clientX,
            startY: event.clientY,
          }
        : null;
    swipe =
      pointers.size === 1 &&
      event.pointerType === "touch" &&
      !zoomed &&
      canNavigate
        ? {
            pointerId: event.pointerId,
            startX: event.clientX,
            startY: event.clientY,
          }
        : null;
    const [first, second] = [...pointers.values()];
    if (first && second) {
      lastTouchTap = null;
      pinch = { distance: pointerDistance(first, second), scale };
      pan = null;
    } else if (scale > 1) {
      pan = {
        pointerId: event.pointerId,
        originX: event.clientX,
        originY: event.clientY,
        startX: translateX,
        startY: translateY,
      };
    }
  }

  function handlePointerMove(event: PointerEvent): void {
    if (!stage || !pointers.has(event.pointerId)) return;
    if (
      tap?.pointerId === event.pointerId &&
      Math.hypot(event.clientX - tap.startX, event.clientY - tap.startY) >= 6
    ) {
      tap = null;
      lastTouchTap = null;
    }
    pointers.set(event.pointerId, event);
    const entries = [...pointers.values()];
    if (pinch && entries.length >= 2) {
      const distance = pointerDistance(entries[0]!, entries[1]!);
      const centerX = (entries[0]!.clientX + entries[1]!.clientX) / 2;
      const centerY = (entries[0]!.clientY + entries[1]!.clientY) / 2;
      zoom(
        pinch.scale * (distance / Math.max(1, pinch.distance)),
        centerX,
        centerY,
      );
      return;
    }
    if (pan?.pointerId === event.pointerId && scale > 1) {
      const limits = translationLimits();
      translateX = clamp(
        pan.startX + event.clientX - pan.originX,
        -limits.x,
        limits.x,
      );
      translateY = clamp(
        pan.startY + event.clientY - pan.originY,
        -limits.y,
        limits.y,
      );
    }
  }

  function handlePointerEnd(event: PointerEvent): void {
    if (!pointers.has(event.pointerId)) return;
    const swipeX = swipe ? event.clientX - swipe.startX : 0;
    const swipeY = swipe ? event.clientY - swipe.startY : 0;
    const swiped =
      event.type === "pointerup" &&
      swipe?.pointerId === event.pointerId &&
      !zoomed &&
      Math.abs(swipeX) >= 50 &&
      Math.abs(swipeX) > Math.abs(swipeY) * 1.5;
    const tapped =
      event.type === "pointerup" &&
      tap?.pointerId === event.pointerId &&
      Math.hypot(event.clientX - tap.startX, event.clientY - tap.startY) < 6;
    tap = null;
    swipe = null;
    pointers.delete(event.pointerId);
    if (stage?.hasPointerCapture?.(event.pointerId))
      stage.releasePointerCapture(event.pointerId);
    if (pan?.pointerId === event.pointerId) pan = null;
    if (pointers.size < 2) {
      pinch = null;
      const remaining = pointers.values().next().value;
      if (remaining && scale > 1) {
        pan = {
          pointerId: remaining.pointerId,
          originX: remaining.clientX,
          originY: remaining.clientY,
          startX: translateX,
          startY: translateY,
        };
      }
    }
    if (swiped) selectImage(activeIndex + (swipeX < 0 ? 1 : -1));
    else if (tapped && event.pointerType === "touch") {
      const now = Date.now();
      if (
        lastTouchTap &&
        now - lastTouchTap.at <= 350 &&
        Math.hypot(
          event.clientX - lastTouchTap.x,
          event.clientY - lastTouchTap.y,
        ) <= 30
      )
        zoom(zoomed ? 1 : 2, event.clientX, event.clientY);
      else lastTouchTap = { at: now, x: event.clientX, y: event.clientY };
    } else {
      lastTouchTap = null;
      if (tapped) zoom(zoomed ? 1 : 2, event.clientX, event.clientY);
    }
  }

  function handleKeydown(event: KeyboardEvent): void {
    if (event.key === "ArrowLeft" && canNavigate) {
      event.preventDefault();
      selectImage(activeIndex - 1);
    } else if (event.key === "ArrowRight" && canNavigate) {
      event.preventDefault();
      selectImage(activeIndex + 1);
    }
  }
</script>

<Dialog
  label={t("Image preview")}
  backdrop="dark"
  {returnFocus}
  onclose={close}
  onkeydown={handleKeydown}
>
  <div class="lightbox-dialog" class:with-filmstrip={canNavigate}>
    <div
      class:zoomed
      class="lightbox-stage"
      role="group"
      tabindex="-1"
      aria-label={t("Zoomable image")}
      title={t(
        "Click or double tap to zoom or fit. Scroll or pinch to zoom; drag to pan when zoomed. Swipe when fitted or use the arrow keys to change photos.",
      )}
      bind:this={stage}
      onpointerdown={handlePointerDown}
      onpointermove={handlePointerMove}
      onpointerup={handlePointerEnd}
      onpointercancel={handlePointerEnd}
      onlostpointercapture={handlePointerEnd}
    >
      {#if active && loadFailed}
        <div class="lightbox-error" role="alert">
          <p>{t("This photo could not be loaded.")}</p>
          <small>{active.alt}</small>
          <button class="button small" type="button" onclick={retryImage}
            >{t("Try again")}</button
          >
        </div>
      {:else if active}
        {#key loadAttempt}<img
            bind:this={activeImage}
            src={active.url}
            alt={active.alt}
            style={`width: ${fitWidth}px; height: ${fitHeight}px; transform: translate(${translateX}px, ${translateY}px) scale(${scale});`}
            onload={updateFit}
            onerror={() => (loadFailed = true)}
            draggable="false"
          />{/key}
      {/if}
      <header class="lightbox-toolbar">
        <span
          >{active?.label ??
            (images.length
              ? t("Image {activeIndex} of {count}", {
                  activeIndex: activeIndex + 1,
                  count: images.length,
                })
              : t("No evidence images"))}</span
        >
        <span class="lightbox-count"
          >{images.length ? activeIndex + 1 : 0} / {images.length}</span
        >
        <button
          class="lightbox-icon-button"
          type="button"
          aria-label={t("Close image preview")}
          title={t("Close image preview")}
          data-autofocus
          onclick={close}><X size={18} /></button
        >
      </header>
      <div class="lightbox-controls" aria-label={t("Image preview controls")}>
        <button
          class="lightbox-icon-button"
          type="button"
          aria-label={t("Zoom out")}
          title={t("Zoom out")}
          disabled={scale <= 1}
          onclick={() => zoom(scale - 0.25)}><Minus size={20} /></button
        >
        <button
          class="lightbox-icon-button"
          type="button"
          aria-label={t("Fit image")}
          title={t("Fit image")}
          onclick={resetTransform}><RotateCcw size={20} /></button
        >
        <button
          class="lightbox-icon-button"
          type="button"
          aria-label={t("Zoom in")}
          title={t("Zoom in")}
          disabled={scale >= 5}
          onclick={() => zoom(scale + 0.25)}><Plus size={20} /></button
        >
      </div>
      {#if canNavigate}
        <button
          class="lightbox-icon-button lightbox-nav previous"
          type="button"
          aria-label={t("Previous image")}
          title={t("Previous image")}
          onclick={() => selectImage(activeIndex - 1)}
          ><ChevronLeft size={28} /></button
        >
        <button
          class="lightbox-icon-button lightbox-nav next"
          type="button"
          aria-label={t("Next image")}
          title={t("Next image")}
          onclick={() => selectImage(activeIndex + 1)}
          ><ChevronRight size={28} /></button
        >
      {/if}
    </div>
    {#if canNavigate}
      <nav class="lightbox-filmstrip" aria-label={t("Evidence images")}>
        {#each images as image, index (image.id)}
          <button
            class:active={index === activeIndex}
            type="button"
            aria-current={index === activeIndex ? "true" : undefined}
            aria-label={t("Open image {index} of {count}", {
              index: index + 1,
              count: images.length,
            })}
            onclick={() => selectImage(index)}
          >
            <img src={image.thumbUrl ?? image.url} alt="" loading="lazy" />
          </button>
        {/each}
      </nav>
    {/if}
  </div>
</Dialog>

<style>
  .lightbox-dialog {
    display: grid;
    grid-template-rows: minmax(0, 1fr);
    width: 100%;
    height: 100dvh;
    overflow: hidden;
    background: #080808;
  }
  .lightbox-dialog.with-filmstrip {
    grid-template-rows: minmax(0, 1fr) auto;
  }
  .lightbox-toolbar {
    position: absolute;
    z-index: 1;
    top: max(0.75rem, env(safe-area-inset-top));
    right: max(0.75rem, env(safe-area-inset-right));
    left: max(0.75rem, env(safe-area-inset-left));
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto auto;
    align-items: center;
    gap: 0.65rem;
    color: #fff;
    font-size: 0.75rem;
    font-weight: 700;
    pointer-events: none;
  }
  .lightbox-toolbar span {
    width: fit-content;
    max-width: 100%;
    overflow: hidden;
    padding: 0.5rem 0.75rem;
    border-radius: 0.65rem;
    background: rgb(20 20 25 / 0.72);
    text-overflow: ellipsis;
    white-space: nowrap;
    backdrop-filter: blur(10px);
  }
  .lightbox-stage {
    position: relative;
    display: flex;
    min-width: 0;
    min-height: 0;
    align-items: center;
    justify-content: center;
    overflow: hidden;
    touch-action: none;
    background: #080808;
    cursor: zoom-in;
  }
  .lightbox-stage.zoomed {
    cursor: grab;
  }
  .lightbox-stage.zoomed:active {
    cursor: grabbing;
  }
  .lightbox-error {
    display: grid;
    max-width: 22rem;
    gap: 0.45rem;
    justify-items: center;
    padding: 1.2rem;
    color: #fff;
    text-align: center;
  }
  .lightbox-error p {
    margin: 0;
    font-weight: 650;
  }
  .lightbox-error small {
    color: rgb(255 255 255 / 0.72);
  }
  .lightbox-stage img {
    display: block;
    flex: none;
    max-width: 100%;
    max-height: 100%;
    object-fit: contain;
    transform-origin: center;
    user-select: none;
    -webkit-user-drag: none;
    pointer-events: none;
    will-change: transform;
  }
  .lightbox-controls {
    position: absolute;
    z-index: 1;
    bottom: max(0.75rem, env(safe-area-inset-bottom));
    left: 50%;
    display: flex;
    gap: 0.35rem;
    padding: 0.3rem;
    border: 1px solid rgb(255 255 255 / 0.2);
    border-radius: 0.9rem;
    background: rgb(20 20 25 / 0.72);
    backdrop-filter: blur(10px);
    transform: translateX(-50%);
    cursor: default;
  }
  .lightbox-icon-button {
    display: inline-flex;
    width: 2.75rem;
    height: 2.75rem;
    align-items: center;
    justify-content: center;
    flex: none;
    padding: 0;
    border: 1px solid rgb(255 255 255 / 0.2);
    border-radius: 0.7rem;
    background: rgb(20 20 25 / 0.72);
    color: #fff;
    backdrop-filter: blur(10px);
    pointer-events: auto;
    cursor: pointer;
  }
  .lightbox-controls .lightbox-icon-button {
    border-color: transparent;
    background: transparent;
  }
  .lightbox-icon-button:hover:not(:disabled) {
    background: rgb(255 255 255 / 0.2);
  }
  .lightbox-icon-button:focus-visible {
    outline: 2px solid #fff;
    outline-offset: 3px;
  }
  .lightbox-icon-button:disabled {
    opacity: 0.4;
    cursor: default;
  }
  .lightbox-nav {
    position: absolute;
    z-index: 1;
    top: 50%;
    transform: translateY(-50%);
  }
  .lightbox-nav.previous {
    left: max(0.75rem, env(safe-area-inset-left));
  }
  .lightbox-nav.next {
    right: max(0.75rem, env(safe-area-inset-right));
  }
  .lightbox-filmstrip {
    display: flex;
    gap: 0.4rem;
    overflow-x: auto;
    padding: 0.5rem max(0.5rem, env(safe-area-inset-right))
      max(0.5rem, env(safe-area-inset-bottom))
      max(0.5rem, env(safe-area-inset-left));
  }
  .lightbox-filmstrip button {
    width: 3.5rem;
    height: 3.5rem;
    flex: 0 0 auto;
    overflow: hidden;
    padding: 0;
    border: 2px solid transparent;
    border-radius: 0.45rem;
    background: var(--canvas);
  }
  .lightbox-filmstrip button.active {
    border-color: var(--accent);
  }
  .lightbox-filmstrip img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  @media (prefers-reduced-motion: reduce) {
    .lightbox-stage img {
      will-change: auto;
    }
  }
  @media (max-width: 560px) {
    .lightbox-toolbar {
      gap: 0.4rem;
    }
  }
</style>
