import type { Provider } from "$lib/api/types";

type TranscriptionMode = "off" | "local" | "remote";
export interface TranscriptionSettingsView {
  mode: TranscriptionMode;
  model_id: string | null;
  provider_connection_id: string | null;
  local_model_id: string;
  version: number;
}
export interface TranscriptionJobView {
  id: string;
  state: "queued" | "running" | "retry_wait" | "succeeded" | "failed";
  provider_mode: "local" | "remote";
  model_id: string;
  observation_id: string;
  media_asset_id: string;
  attempts: number;
  failure_code: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface TranscriptionJobPage {
  items: TranscriptionJobView[];
  total: number;
  next_cursor: string | null;
  has_more: boolean;
}
export interface TranscriptionDraft {
  mode: TranscriptionMode;
  providerId: string;
  modelId: string;
}

export function transcriptionProviders(
  providers: readonly Provider[],
): Provider[] {
  return providers.filter(
    (provider) =>
      ["openai", "openai_compatible"].includes(provider.provider_type) &&
      provider.lifecycle_state !== "retired",
  );
}
export function transcriptionDraftFor(
  settings: TranscriptionSettingsView | null,
): TranscriptionDraft {
  return {
    mode: settings?.mode ?? "off",
    providerId: settings?.provider_connection_id ?? "",
    modelId:
      settings?.mode === "remote"
        ? (settings.model_id ?? "gpt-transcribe")
        : "gpt-transcribe",
  };
}
export function transcriptionSettingsPayload(
  draft: TranscriptionDraft,
  settings: TranscriptionSettingsView,
) {
  return {
    mode: draft.mode,
    expected_version: settings.version,
    provider_connection_id: draft.mode === "remote" ? draft.providerId : null,
    model_id:
      draft.mode === "remote"
        ? draft.modelId.trim()
        : draft.mode === "local"
          ? settings.local_model_id
          : null,
  };
}
