<script lang="ts">
  import { renderSVG } from "uqr";
  import type {
    CustomPrinterMedia,
    PrinterMediaPreset,
    LabelTemplateRevision,
  } from "$lib/api/types";
  import { t } from "$lib/i18n";
  const {
    media,
    template,
  }: {
    media: CustomPrinterMedia | PrinterMediaPreset | null;
    template: LabelTemplateRevision | undefined;
  } = $props();
  const samplePayload = "P1:01HXTDH368FPVB378J12MW0NMJ";
  const sampleHumanCode = "067Q9-P4CS1-=";
  const qrUrl = $derived.by(() => {
    const code = template?.specification.code;
    if (!code || code.format !== "qr") return "";
    const svg = renderSVG(
      code.payload === "human_code" ? sampleHumanCode : samplePayload,
      {
        ecc: code.error_correction,
        border: code.quiet_zone_modules,
        pixelSize: 3,
      },
    );
    return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
  });
</script>

<section class="card preview-card">
  <div class="card-header">
    <div>
      <p class="eyebrow">{t("Deterministic preview")}</p>
      <h2>
        {media
          ? "name" in media
            ? media.name
            : media.display_name
          : t("No stock selected")}
      </h2>
    </div>
    <span class="preview-size"
      >{t("{width} × {height} mm", {
        width: media?.width_mm ?? 50,
        height: media?.height_mm ?? 30,
      })}</span
    >
  </div>
  <div class="label-stage">
    <div
      class="label-preview"
      style:aspect-ratio={`${media?.width_mm ?? 50} / ${media?.height_mm ?? 30}`}
    >
      {#if qrUrl}<div class="qr-code">
          <img src={qrUrl} alt={t("Sample label QR code")} />
        </div>{/if}
      <div class="label-copy">
        {#if template?.specification.fields.human_code !== false}<strong
            >{sampleHumanCode}</strong
          >{/if}
        {#if template?.specification.fields.name !== false}<span
            >{t("Vintage glassware")}</span
          >{/if}
        {#if template?.specification.fields.kind !== false}<small
            >{t("Box · Garage")}</small
          >{/if}
        {#if template?.specification.fields.breadcrumb}<small
            >{t("Home / Garage / Cabinet 2")}</small
          >{/if}
      </div>
    </div>
  </div>
  <p class="preview-note">
    {t(
      "The QR contains the compact 128-bit Pandary identity. Text is useful; the code remains authoritative.",
    )}
  </p>
</section>

<style>
  .preview-size {
    color: var(--muted);
    font-variant-numeric: tabular-nums;
    font-size: 0.72rem;
  }
  .label-stage {
    display: grid;
    min-height: 15rem;
    padding: 1.4rem;
    place-items: center;
    background: color-mix(in srgb, var(--canvas) 68%, var(--line));
  }
  .label-preview {
    display: flex;
    width: min(100%, 28rem);
    min-height: 7rem;
    align-items: center;
    gap: 5%;
    padding: 4%;
    overflow: hidden;
    border: 1px solid #d7d2c7;
    border-radius: 0.35rem;
    background: #fff;
    box-shadow: 0 0.8rem 2rem rgb(30 25 20 / 0.12);
    color: #080808;
  }
  .qr-code {
    flex: 0 1 42%;
    line-height: 0;
  }
  .qr-code img {
    display: block;
    width: 100%;
    height: auto;
  }
  .label-copy {
    display: grid;
    min-width: 0;
    flex: 1;
    line-height: 1.15;
  }
  .label-copy strong {
    font-family: ui-monospace, monospace;
    font-size: clamp(0.8rem, 2.3vw, 1.45rem);
    letter-spacing: 0.03em;
  }
  .label-copy span {
    overflow: hidden;
    margin-top: 0.35rem;
    font-size: clamp(0.65rem, 1.4vw, 0.95rem);
    font-weight: 720;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .label-copy small {
    margin-top: 0.12rem;
    color: #444;
    font-size: clamp(0.46rem, 1vw, 0.65rem);
  }
  .preview-note {
    margin: 0;
    padding: 0.75rem 1.2rem 1rem;
    color: var(--muted);
    font-size: 0.68rem;
  }
  @media (max-width: 520px) {
    .label-stage {
      padding: 0.7rem;
    }
  }
</style>
