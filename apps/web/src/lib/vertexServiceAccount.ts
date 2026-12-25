import { t } from "$lib/i18n";

export function parseVertexServiceAccount(
  raw: string,
): Record<string, unknown> {
  if (!raw.trim()) throw new Error(t("Paste the Vertex service account JSON."));
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw new Error(t("The service account JSON is not valid JSON."));
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error(
      t("The service account credential must be one JSON object."),
    );
  }
  const serviceAccount = parsed as Record<string, unknown>;
  if (
    typeof serviceAccount.project_id !== "string" ||
    !serviceAccount.project_id.trim()
  ) {
    throw new Error(t("The service account JSON does not contain project_id."));
  }
  return serviceAccount;
}
