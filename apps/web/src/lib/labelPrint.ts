import { renderSVG } from "uqr";

export interface PrintableLabel {
  /** The record's name as the catalogue shows it. */
  title: string;
  /** The record code, when it has one; it leads the label. */
  code?: string | null;
  human_code: string;
  /** The scannable payload, such as `P1:…`. */
  payload: string;
}

function escapeHtml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

/** The browser-print document for one 62 × 35 mm label, QR code included. */
export function labelPrintDocument(label: PrintableLabel): string {
  const qr = renderSVG(label.payload, { ecc: "M", border: 1, pixelSize: 4 });
  const codes = label.code
    ? `<h1>${escapeHtml(label.code)}</h1><p class="permanent">${escapeHtml(label.human_code)}</p>`
    : `<h1>${escapeHtml(label.human_code)}</h1>`;
  return (
    `<!doctype html><html><head><title>${escapeHtml(label.human_code)}</title><style>` +
    "@page{size:62mm 35mm;margin:2mm}" +
    "body{font-family:system-ui,sans-serif;margin:0}" +
    "main{display:grid;grid-template-columns:29mm 1fr;align-items:center;gap:2mm;height:31mm}" +
    ".qr svg{display:block;width:29mm;height:29mm}" +
    "h1{font-size:15pt;margin:0 0 1mm;overflow-wrap:anywhere}" +
    "p{font-size:8pt;margin:0.5mm 0;overflow-wrap:anywhere}" +
    ".name{font-size:10pt;font-weight:700}.permanent{font-size:9pt;letter-spacing:.06em}" +
    `</style></head><body><main><div class="qr">${qr}</div><div><p class="name">${escapeHtml(label.title)}</p>${codes}</div></main>` +
    "<script>window.onload=()=>window.print()</script></body></html>"
  );
}

/** Opens the label in a small window and starts the browser's print dialog. */
export function printLabel(label: PrintableLabel): boolean {
  const windowRef = window.open("", "_blank", "width=500,height=360");
  if (!windowRef) return false;
  windowRef.document.write(labelPrintDocument(label));
  windowRef.document.close();
  return true;
}
