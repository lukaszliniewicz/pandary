<script lang="ts">
  import {
    MIN_SPLIT_CROP_SIZE,
    canonicalSplitCropRect,
    splitCropContentRect,
    splitCropNormalizedPoint,
    type SplitCropRect,
  } from "$lib/splitEditor";
  import { t } from "$lib/i18n";

  /**
   * A crop rectangle over one photo: drag it, drag its handles, or set its
   * edges with the sliders. The rectangle is normalised to the photo as
   * oriented (0 to 1 on each axis), the shape the crop API takes.
   */
  type DragMode =
    | "move"
    | "north"
    | "south"
    | "east"
    | "west"
    | "northeast"
    | "northwest"
    | "southwest"
    | "southeast";

  interface Props {
    src: string;
    alt: string;
    /** Trusted pixel width and height of the photo as oriented. */
    sourceWidth: number;
    sourceHeight: number;
    rect: SplitCropRect;
    disabled?: boolean;
    surfaceLabel: string;
    controlsLabel: string;
    /** Tuck the numeric edge controls behind a disclosure. */
    collapseControls?: boolean;
    onchange: (rect: SplitCropRect) => void;
  }

  const {
    src,
    alt,
    sourceWidth,
    sourceHeight,
    rect,
    disabled = false,
    surfaceLabel,
    controlsLabel,
    collapseControls = false,
    onchange,
  }: Props = $props();

  const HANDLES: ReadonlyArray<readonly [DragMode, string, string]> = [
    ["northwest", t("top left"), t("Resize crop from the top left edge")],
    ["north", t("top"), t("Resize crop from the top edge")],
    ["northeast", t("top right"), t("Resize crop from the top right edge")],
    ["east", t("right"), t("Resize crop from the right edge")],
    [
      "southeast",
      t("bottom right"),
      t("Resize crop from the bottom right edge"),
    ],
    ["south", t("bottom"), t("Resize crop from the bottom edge")],
    ["southwest", t("bottom left"), t("Resize crop from the bottom left edge")],
    ["west", t("left"), t("Resize crop from the left edge")],
  ];
  const CONTROLS: ReadonlyArray<
    readonly [keyof SplitCropRect, string, string, string]
  > = [
    [
      "x",
      t("Left edge"),
      t("Left edge crop percentage"),
      t("Left edge crop percentage value"),
    ],
    [
      "y",
      t("Top edge"),
      t("Top edge crop percentage"),
      t("Top edge crop percentage value"),
    ],
    [
      "width",
      t("Width"),
      t("Width crop percentage"),
      t("Width crop percentage value"),
    ],
    [
      "height",
      t("Height"),
      t("Height crop percentage"),
      t("Height crop percentage value"),
    ],
  ];

  let drag: {
    pointerId: number;
    mode: DragMode;
    startX: number;
    startY: number;
    initial: SplitCropRect;
  } | null = null;
  // Where the photo sits inside the surface once object-fit has letterboxed it.
  let content = $state({ x: 0, y: 0, width: 1, height: 1 });

  function emit(next: SplitCropRect): void {
    if (!disabled) onchange(canonicalSplitCropRect(next));
  }

  function pointerPoint(
    event: PointerEvent,
    surface: HTMLElement,
  ): { x: number; y: number } {
    const bounds = surface.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return { x: 0, y: 0 };
    return splitCropNormalizedPoint(
      bounds.width,
      bounds.height,
      sourceWidth,
      sourceHeight,
      event.clientX - bounds.left,
      event.clientY - bounds.top,
    );
  }

  function beginDrag(event: PointerEvent, mode: DragMode): void {
    if (disabled || drag) return;
    const target = event.currentTarget;
    if (!(target instanceof HTMLElement)) return;
    const surface = target.closest<HTMLElement>(".crop-image-surface");
    if (!surface) return;
    event.preventDefault();
    event.stopPropagation();
    // The press does not move focus, so a number being typed is committed here;
    // left in its field, it would overwrite the dragged edge later.
    if (typingField && document.activeElement instanceof HTMLElement)
      document.activeElement.blur();
    surface.setPointerCapture(event.pointerId);
    const point = pointerPoint(event, surface);
    drag = {
      pointerId: event.pointerId,
      mode,
      startX: point.x,
      startY: point.y,
      initial: rect,
    };
  }

  function moveDrag(event: PointerEvent): void {
    if (disabled || !drag || drag.pointerId !== event.pointerId) return;
    const point = pointerPoint(event, event.currentTarget as HTMLElement);
    const { initial, mode } = drag;
    const deltaX = point.x - drag.startX;
    const deltaY = point.y - drag.startY;
    let left = initial.x;
    let top = initial.y;
    let right = initial.x + initial.width;
    let bottom = initial.y + initial.height;

    if (mode === "move") {
      left = Math.min(1 - initial.width, Math.max(0, initial.x + deltaX));
      top = Math.min(1 - initial.height, Math.max(0, initial.y + deltaY));
      right = left + initial.width;
      bottom = top + initial.height;
    } else {
      if (mode.includes("west"))
        left = Math.min(
          right - MIN_SPLIT_CROP_SIZE,
          Math.max(0, initial.x + deltaX),
        );
      if (mode.includes("east"))
        right = Math.max(
          left + MIN_SPLIT_CROP_SIZE,
          Math.min(1, initial.x + initial.width + deltaX),
        );
      if (mode.includes("north"))
        top = Math.min(
          bottom - MIN_SPLIT_CROP_SIZE,
          Math.max(0, initial.y + deltaY),
        );
      if (mode.includes("south"))
        bottom = Math.max(
          top + MIN_SPLIT_CROP_SIZE,
          Math.min(1, initial.y + initial.height + deltaY),
        );
    }
    emit({ x: left, y: top, width: right - left, height: bottom - top });
  }

  function endDrag(event: PointerEvent): void {
    if (!drag || drag.pointerId !== event.pointerId) return;
    const target = event.currentTarget;
    if (
      target instanceof HTMLElement &&
      target.hasPointerCapture(event.pointerId)
    ) {
      target.releasePointerCapture(event.pointerId);
    }
    drag = null;
  }

  // A number field keeps what is being typed until it is committed (Enter,
  // leaving the field, or a spinner step); rewriting it on every keystroke
  // turned "6" into "6.0" and made 60 impossible to type.
  let typingField = $state<keyof SplitCropRect | null>(null);
  let typedValue = $state("");

  function commitTyped(field: keyof SplitCropRect, value: string): void {
    // An emptied field goes back to the current value rather than to zero.
    if (value.trim() !== "") setPercentage(field, value);
    typedValue = (rect[field] * 100).toFixed(1);
  }

  function setPercentage(field: keyof SplitCropRect, value: string): void {
    const percentage = Number(value);
    if (!Number.isFinite(percentage)) return;
    emit({ ...rect, [field]: percentage / 100 });
  }

  function measure(
    node: HTMLElement,
    dimensions: { width: number; height: number },
  ): {
    update(next: { width: number; height: number }): void;
    destroy(): void;
  } {
    let current = dimensions;
    const read = (): void => {
      const bounds = node.getBoundingClientRect();
      content = splitCropContentRect(
        bounds.width,
        bounds.height,
        current.width,
        current.height,
      );
    };
    read();
    const observer =
      typeof ResizeObserver === "undefined" ? null : new ResizeObserver(read);
    observer?.observe(node);
    return {
      update(next): void {
        current = next;
        read();
      },
      destroy(): void {
        observer?.disconnect();
      },
    };
  }

  const box = (value: {
    x: number;
    y: number;
    width: number;
    height: number;
  }) =>
    `left: ${value.x * 100}%; top: ${value.y * 100}%; width: ${value.width * 100}%; height: ${value.height * 100}%`;
</script>

<div
  class="crop-image-surface"
  role="group"
  aria-label={surfaceLabel}
  style={`--crop-aspect: ${sourceWidth} / ${sourceHeight}; --crop-ratio: ${sourceWidth / sourceHeight}`}
  use:measure={{ width: sourceWidth, height: sourceHeight }}
  onpointermove={moveDrag}
  onpointerup={endDrag}
  onpointercancel={endDrag}
  onlostpointercapture={endDrag}
>
  <img {src} {alt} />
  <div class="crop-painted-clip" style={box(content)}>
    <div
      class="crop-rectangle"
      role="presentation"
      style={box(rect)}
      onpointerdown={(event) => beginDrag(event, "move")}
    ></div>
  </div>
  <div class="crop-handle-layer" style={box(content)}>
    <div class="crop-handle-rectangle" style={box(rect)}>
      {#each HANDLES as handle (handle[0])}
        <button
          class={`crop-handle ${handle[0]}`}
          type="button"
          aria-label={handle[2]}
          {disabled}
          onpointerdown={(event) => beginDrag(event, handle[0])}
        ></button>
      {/each}
    </div>
  </div>
</div>
{#snippet edgeControls()}
  <div class="crop-controls" role="group" aria-label={controlsLabel}>
    {#each CONTROLS as control (control[0])}
      {@const field = control[0]}
      {@const percentage = rect[field] * 100}
      {@const minimum =
        field === "width" || field === "height" ? MIN_SPLIT_CROP_SIZE * 100 : 0}
      <label class="field crop-control">
        <span>{control[1]}</span>
        <input
          type="range"
          min={minimum}
          max="100"
          step="0.1"
          value={percentage}
          {disabled}
          aria-label={control[2]}
          oninput={(event) => setPercentage(field, event.currentTarget.value)}
        />
        <input
          class="input crop-percentage"
          type="number"
          min={minimum}
          max="100"
          step="0.1"
          value={typingField === field ? typedValue : percentage.toFixed(1)}
          {disabled}
          aria-label={control[3]}
          onfocus={() => {
            typingField = field;
            typedValue = percentage.toFixed(1);
          }}
          oninput={(event) => (typedValue = event.currentTarget.value)}
          onchange={(event) => commitTyped(field, event.currentTarget.value)}
          onblur={() => (typingField = null)}
        />
      </label>
    {/each}
  </div>
{/snippet}

{#if collapseControls}
  <details class="crop-precise">
    <summary>{t("Set the edges by number")}</summary>
    {@render edgeControls()}
  </details>
{:else}
  {@render edgeControls()}
{/if}

<style>
  .crop-image-surface {
    position: relative;
    /* As wide as fits without the height limit letterboxing the photo. */
    width: min(
      100%,
      var(--crop-surface-width, 34rem),
      var(--crop-surface-height, 28rem) * var(--crop-ratio)
    );
    aspect-ratio: var(--crop-aspect);
    max-height: var(--crop-surface-height, 28rem);
    margin-inline: auto;
    overflow: visible;
    touch-action: none;
    user-select: none;
    background: var(--paper);
  }
  .crop-image-surface > img {
    display: block;
    width: 100%;
    height: 100%;
    object-fit: contain;
    pointer-events: none;
  }
  .crop-painted-clip {
    position: absolute;
    z-index: 1;
    overflow: hidden;
    pointer-events: none;
  }
  .crop-handle-layer {
    position: absolute;
    z-index: 2;
    overflow: visible;
    pointer-events: none;
  }
  .crop-handle-rectangle {
    position: absolute;
    overflow: visible;
    pointer-events: none;
  }
  .crop-rectangle {
    position: absolute;
    box-sizing: border-box;
    border: 2px solid var(--accent);
    background: color-mix(in srgb, var(--accent) 14%, transparent);
    box-shadow: 0 0 0 9999px rgb(0 0 0 / 42%);
    cursor: move;
    touch-action: none;
    pointer-events: auto;
  }
  .crop-handle {
    position: absolute;
    z-index: 1;
    width: 2.75rem;
    height: 2.75rem;
    padding: 0;
    border: 0;
    border-radius: 999px;
    background: transparent;
    pointer-events: auto;
    touch-action: none;
  }
  .crop-handle::after {
    display: block;
    width: 0.82rem;
    height: 0.82rem;
    margin: auto;
    border: 2px solid var(--paper);
    border-radius: 999px;
    background: var(--accent);
    content: "";
  }
  .crop-handle:focus-visible {
    outline: 3px solid var(--ink);
    outline-offset: 2px;
  }
  .crop-handle.northwest {
    top: 0;
    left: 0;
    cursor: nwse-resize;
  }
  .crop-handle.north {
    top: 0;
    left: calc(50% - 1.375rem);
    cursor: ns-resize;
  }
  .crop-handle.northeast {
    top: 0;
    right: 0;
    cursor: nesw-resize;
  }
  .crop-handle.east {
    top: calc(50% - 1.375rem);
    right: 0;
    cursor: ew-resize;
  }
  .crop-handle.southeast {
    right: 0;
    bottom: 0;
    cursor: nwse-resize;
  }
  .crop-handle.south {
    bottom: 0;
    left: calc(50% - 1.375rem);
    cursor: ns-resize;
  }
  .crop-handle.southwest {
    bottom: 0;
    left: 0;
    cursor: nesw-resize;
  }
  .crop-handle.west {
    top: calc(50% - 1.375rem);
    left: 0;
    cursor: ew-resize;
  }
  .crop-controls {
    display: grid;
    grid-template-columns: repeat(4, minmax(8rem, 1fr));
    gap: 0.5rem;
  }
  .crop-control {
    gap: 0.3rem;
  }
  .crop-precise > summary {
    width: fit-content;
    color: var(--muted);
    font-size: 0.9rem;
    cursor: pointer;
  }
  .crop-precise[open] > summary {
    margin-bottom: 0.5rem;
  }
  .crop-control input[type="range"] {
    width: 100%;
    min-height: 2.75rem;
    margin: 0;
  }
  .crop-percentage {
    min-height: 2.75rem;
  }
  @media (max-width: 620px) {
    .crop-controls {
      grid-template-columns: 1fr 1fr;
    }
  }
</style>
