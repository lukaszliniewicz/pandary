export interface EvidenceLightboxImage {
  /** A stable, record-local identity. Media URLs are supplied by the caller. */
  id: string;
  url: string;
  /** A small rendition for the filmstrip; the full `url` is used when absent. */
  thumbUrl?: string;
  alt: string;
  label?: string;
}

interface Size {
  width: number;
  height: number;
}
interface Point {
  x: number;
  y: number;
}

export function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value));
}

export function fitImage(stage: Size, image: Size): Size {
  if (!image.width || !image.height) return { width: 0, height: 0 };
  const ratio = Math.min(
    stage.width / image.width,
    stage.height / image.height,
  );
  return { width: image.width * ratio, height: image.height * ratio };
}

export function translationLimits(
  stage: Size,
  image: Size,
  scale: number,
): Point {
  return {
    x: Math.max(0, (image.width * scale - stage.width) / 2),
    y: Math.max(0, (image.height * scale - stage.height) / 2),
  };
}

/** Keep the same image point beneath a cursor relative to the stage center. */
export function anchoredTranslation(
  translation: Point,
  cursor: Point,
  previousScale: number,
  nextScale: number,
): Point {
  return {
    x: cursor.x - ((cursor.x - translation.x) / previousScale) * nextScale,
    y: cursor.y - ((cursor.y - translation.y) / previousScale) * nextScale,
  };
}
