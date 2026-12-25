import { locale, t } from "$lib/i18n";

export type IntegrationScope =
  | "catalogue:read"
  | "catalogue:write"
  | "processing:run"
  | "review:write"
  | "capture:write";

export interface IntegrationCredential {
  id: string;
  name: string;
  scopes: IntegrationScope[];
  workspace_id: string;
  workspace_slug: string;
  created_at: string;
  last_used_at: string | null;
  expires_at: string;
  revoked_at: string | null;
}

export interface IntegrationIssueResponse {
  credential: IntegrationCredential;
  access_token: string;
}

export interface IntegrationApprovalRequest {
  user_code: string;
  name: string;
  scopes: IntegrationScope[];
  expires_in_days: number;
  workspace_slug: string | null;
  expires_at: string;
  status: "pending" | "approved" | "denied" | "expired" | "revoked";
}

export interface IntegrationDecision {
  status: "approved" | "denied";
  credential: IntegrationCredential | null;
}

export const integrationPermissions: Record<
  IntegrationScope,
  { label: string; description: string }
> = {
  "capture:write": {
    label: t("Upload captures"),
    description: t(
      "Upload photos or PDFs and create catalogue captures. Processing and review require separate permissions.",
    ),
  },
  "catalogue:read": {
    label: t("Read catalogue"),
    description: t("Browse records, photos, metadata and processing status."),
  },
  "catalogue:write": {
    label: t("Organise catalogue"),
    description: t(
      "Rename and move records and places, set codes, categories and tags, archive and delete.",
    ),
  },
  "processing:run": {
    label: t("Process captures"),
    description: t(
      "Start, retry and cancel work, and submit classification results.",
    ),
  },
  "review:write": {
    label: t("Review proposals"),
    description: t("Accept, edit or reject proposed catalogue changes."),
  },
};

export function integrationDate(value: string | null): string {
  if (!value) return t("Never");
  return new Intl.DateTimeFormat(locale(), {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value));
}

export function integrationImportCommand(
  origin: string,
  credential: IntegrationCredential,
): string {
  const quote = (value: string) => `'${value.replaceAll("'", "'\\''")}'`;
  return [
    "pandary-mcp-login",
    "--server",
    quote(origin),
    "--workspace",
    quote(credential.workspace_slug),
    "--name",
    quote(credential.name),
    "--token",
  ].join(" ");
}
