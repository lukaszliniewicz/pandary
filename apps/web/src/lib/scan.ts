import { api, ApiError } from "$lib/api/client";
import type { components } from "$lib/api/openapi.gen";
import { t } from "$lib/i18n";

/** What a QR code or barcode turned out to be. */
export type Scan =
  | { kind: "label"; code: string }
  | { kind: "isbn"; digits: string }
  | { kind: "barcode"; digits: string }
  | { kind: "other" };

type Label = components["schemas"]["pandary__api__labels__LabelView"];

const UUID = /^\{?[0-9a-f]{8}-?(?:[0-9a-f]{4}-?){3}[0-9a-f]{12}\}?$/i;
const HUMAN_CODE =
  /^[0-9A-HJKMNP-TV-Z]{5}-[0-9A-HJKMNP-TV-Z]{5}-[0-9A-Z*~$=]$/i;

/** A label as its QR code holds it, which nobody would type as a search. */
export function isLabelPayload(text: string): boolean {
  return /^(?:P1:[0-9A-Z]{26}|pandary:v1:.+)$/i.test(text.trim());
}

/** Whether 13 digits are a book's number: right prefix, right check digit. */
export function isIsbn13(text: string): boolean {
  if (!/^97[89]\d{10}$/.test(text)) return false;
  const sum = [...text].reduce(
    (total, digit, index) => total + Number(digit) * (index % 2 ? 3 : 1),
    0,
  );
  return sum % 10 === 0;
}

export function readScan(raw: string): Scan {
  const text = raw.trim();
  if (isLabelPayload(text) || UUID.test(text) || HUMAN_CODE.test(text))
    return { kind: "label", code: text };
  if (isIsbn13(text)) return { kind: "isbn", digits: text };
  if (/^\d{8,14}$/.test(text)) return { kind: "barcode", digits: text };
  return { kind: "other" };
}

/** The record a label is on, or in words why there is none to go to. */
export async function findLabelled(
  code: string,
): Promise<{ nodeId: string } | { problem: string }> {
  try {
    const label = await api<Label>(`/labels/${encodeURIComponent(code)}`);
    return label.node_id
      ? { nodeId: label.node_id }
      : { problem: t("This label is not attached to anything yet.") };
  } catch (error) {
    if (error instanceof ApiError && error.status === 404)
      return { problem: t("No label like that exists in this workspace.") };
    return {
      problem: t("The label could not be looked up just now. Try again."),
    };
  }
}

type Decoder = (image: ImageData) => Promise<string | null>;
let decoder: Promise<Decoder> | null = null;

/** Fetches the decoder on first use: about 420 KB that most visits never need. */
export function loadDecoder(): Promise<Decoder> {
  decoder ??= (async () => {
    const [{ prepareZXingModule, readBarcodes }, wasm] = await Promise.all([
      import("zxing-wasm/reader"),
      import("zxing-wasm/reader/zxing_reader.wasm?url"),
    ]);
    await prepareZXingModule({
      // The package would fetch this file from a public CDN otherwise.
      overrides: { locateFile: () => wasm.default },
      fireImmediately: true,
    });
    return async (image: ImageData) => {
      const [found] = await readBarcodes(image, {
        formats: ["QRCode", "EAN13"],
        maxNumberOfSymbols: 1,
      });
      return found?.text || null;
    };
  })();
  decoder.catch(() => (decoder = null));
  return decoder;
}

const MAX_SIDE = 1600;

/** Draws a video frame or a picture small enough to decode quickly. */
export function imageDataOf(
  source: CanvasImageSource,
  width: number,
  height: number,
): ImageData | null {
  const scale = Math.min(1, MAX_SIDE / Math.max(width, height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context || !canvas.width || !canvas.height) return null;
  context.drawImage(source, 0, 0, canvas.width, canvas.height);
  return context.getImageData(0, 0, canvas.width, canvas.height);
}
