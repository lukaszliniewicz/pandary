import type { CustomPrinterMedia, PrinterProfile } from "$lib/api/types";

export function printerProfilePayload(draft: {
  name: string;
  modelKey: string;
  mediaChoice: string;
  agentId: string;
  templateChoice: string;
  settings: Record<string, number | string>;
}): Pick<
  PrinterProfile,
  | "display_name"
  | "catalog_model_key"
  | "media_profile_id"
  | "catalog_media_key"
  | "assigned_agent_id"
  | "default_template_key"
  | "default_template_revision"
  | "setting_overrides"
> {
  const [templateKey, revision = "1"] = draft.templateChoice.split("@");
  const [source, mediaId] = draft.mediaChoice.split(":", 2);
  return {
    display_name: draft.name.trim(),
    catalog_model_key: draft.modelKey,
    media_profile_id: source === "custom" ? mediaId : null,
    catalog_media_key: source === "catalog" ? mediaId : null,
    assigned_agent_id: draft.agentId || null,
    default_template_key: templateKey,
    default_template_revision: Number(revision),
    setting_overrides: { ...draft.settings },
  };
}

export function printerMediaPayload(draft: {
  id: string;
  key: string;
  name: string;
  type: "continuous" | "die_cut";
  width: number;
  height: number;
  gap: number;
}): Pick<
  CustomPrinterMedia,
  | "id"
  | "stable_key"
  | "display_name"
  | "media_type"
  | "shape"
  | "width_mm"
  | "height_mm"
  | "gap_mm"
  | "preferred_rotation"
> {
  return {
    id: draft.id,
    stable_key: draft.key.trim(),
    display_name: draft.name.trim(),
    media_type: draft.type,
    shape: "rectangle",
    width_mm: draft.width,
    height_mm: draft.type === "continuous" ? null : draft.height,
    gap_mm: draft.type === "continuous" ? 0 : draft.gap,
    preferred_rotation: "auto",
  };
}
