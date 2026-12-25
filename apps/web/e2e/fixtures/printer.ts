import type {
  LabelTemplateRevision,
  PrinterCatalogue,
  PrinterMediaCatalogue,
  PrinterProfile,
  PrintingPolicy,
} from "../../src/lib/api/types";
const timestamp = "2026-10-05T00:00:00Z";
export const catalogue: PrinterCatalogue = {
  schema_version: 1,
  catalog_revision: "fixture",
  stats: {},
  media_presets: [],
  models: [
    {
      key: "fixture-printer",
      display_name: "Fixture printer",
      marketing_name: null,
      vendor: "Fixture",
      android_support: "implemented",
      protocol: { family: "fixture", variant: null },
      transport: { kind: "bluetooth", chunk_size: null, delay_ms: null },
      geometry: {
        dpi: 203,
        head_width_dots: 384,
        printable_width_dots: 384,
        left_offset_dots: 0,
        max_feed_dots: null,
      },
      image_pipeline: { encoding: "mono", formats: ["raster"] },
      capabilities: {
        density: { available: true, default: 3, min: 1, max: 5 },
      },
      media_preset_keys: ["fixture-stock"],
      detection_rules: [],
    },
  ],
};
export const media: PrinterMediaCatalogue = {
  built_in: [
    {
      key: "fixture-stock",
      name: "Fixture 50 × 30",
      description: null,
      vendor: "Fixture",
      media_type: "die_cut",
      shape: "rectangle",
      width_mm: 50,
      height_mm: 30,
      rotation: "auto",
    },
  ],
  custom: [],
};
export function template(
  overrides: Partial<LabelTemplateRevision> = {},
): LabelTemplateRevision {
  return {
    id: "template-1",
    stable_key: "standard",
    revision: 1,
    display_name: "Standard identity label",
    layout_family: "adaptive",
    specification: {
      schema_version: 1,
      layout: "adaptive",
      code: {
        format: "qr",
        payload: "label_token",
        error_correction: "Q",
        quiet_zone_modules: 4,
        minimum_module_dots: 2,
        preferred_module_dots: 3,
      },
      fields: {
        human_code: true,
        code: true,
        name: true,
        kind: true,
        breadcrumb: false,
      },
      margins_mm: 1,
      orientation: "auto",
    },
    lifecycle_state: "active",
    activated_at: timestamp,
    retired_at: null,
    created_at: timestamp,
    ...overrides,
  };
}
export function profile(
  overrides: Partial<PrinterProfile> = {},
): PrinterProfile {
  return {
    id: "profile-1",
    display_name: "Workshop printer",
    catalog_model_key: "fixture-printer",
    catalog_revision: "fixture",
    media_profile_id: null,
    catalog_media_key: "fixture-stock",
    assigned_agent_id: null,
    default_template_key: "standard",
    default_template_revision: 1,
    setting_overrides: { density: 3 },
    version: 1,
    lifecycle_state: "active",
    last_test_status: "unknown",
    last_tested_at: null,
    created_at: timestamp,
    updated_at: timestamp,
    ...overrides,
  };
}
export function policy(
  overrides: Partial<PrintingPolicy> = {},
): PrintingPolicy {
  return {
    id: "policy-1",
    default_profile_id: "profile-1",
    default_template_key: "standard",
    default_template_revision: 1,
    on_label_create: "ask",
    default_copies: 2,
    version: 1,
    created_at: timestamp,
    updated_at: timestamp,
    ...overrides,
  };
}
