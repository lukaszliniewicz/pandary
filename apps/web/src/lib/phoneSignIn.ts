import { t } from "$lib/i18n";

export type ConnectionArtifactKind =
  "loading" | "domain" | "pairing" | "unavailable";
export interface ConnectionStatus {
  installation_id: string | null;
  canonical_origin: string | null;
}

export interface PairingGrantIssueResponse {
  id: string;
  grant: string;
  expires_at: string;
  installation_id?: string;
  canonical_origin?: string;
  account_display_name?: string | null;
  workspace_name?: string | null;
  account?: { display_name?: string | null; email?: string | null };
  workspace?: { name?: string | null; slug?: string | null };
}

interface PairingTrustMaterial {
  origin: string;
  installationId: string;
  trust: "platform" | "private_ca";
  caDer?: string;
  caSha256?: string;
}

export interface SignInGrantState {
  id: string;
  grant: string;
  expiresAt: string;
  accountName: string;
  workspaceName: string;
  uri: string;
}

export function formatCountdown(totalSeconds: number): string {
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = String(totalSeconds % 60).padStart(2, "0");
  return `${minutes}:${seconds}`;
}

function exactQueryKeys(url: URL): string[] | null {
  const keys = Array.from(url.searchParams.keys());
  return new Set(keys).size === keys.length ? keys : null;
}

function isCanonicalHttpsOrigin(value: string, privateCa: boolean): boolean {
  try {
    const origin = new URL(value);
    // Only the exact canonical form is pinned: no default port, no trailing
    // slash, lower-case host, no empty query or fragment.
    if (
      value !== origin.origin ||
      origin.protocol !== "https:" ||
      origin.username !== "" ||
      origin.password !== "" ||
      origin.pathname !== "/" ||
      origin.search !== "" ||
      origin.hash !== ""
    ) {
      return false;
    }
    if (privateCa)
      return (
        origin.hostname !== "" &&
        !origin.hostname.endsWith(".") &&
        origin.port !== "0"
      );
    if (origin.port !== "") return false;
    return origin.hostname.includes(".") && !origin.hostname.endsWith(".local");
  } catch {
    return false;
  }
}

export function isUuid(value: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(
    value,
  );
}

export function parseConnectionTrustMaterial(
  connectionArtifact: string | null,
  connectionArtifactKind: ConnectionArtifactKind,
): PairingTrustMaterial {
  if (connectionArtifact === null) {
    throw new Error(t("This server has no verified connection identity yet."));
  }
  let uri: URL;
  try {
    uri = new URL(connectionArtifact.trim());
  } catch {
    throw new Error(t("The server connection artifact is malformed."));
  }
  if (
    uri.protocol !== "pandary:" ||
    uri.pathname !== "/" ||
    uri.username !== "" ||
    uri.password !== "" ||
    uri.port !== ""
  ) {
    throw new Error(t("The server connection artifact is malformed."));
  }
  const keys = exactQueryKeys(uri);
  if (keys === null)
    throw new Error(t("The server connection artifact is malformed."));
  const params = uri.searchParams;
  if (params.get("v") !== "1") {
    throw new Error(t("This server uses an unsupported connection artifact."));
  }
  const origin = params.get("origin");
  const installationId = params.get("id");
  if (origin === null || installationId === null || !isUuid(installationId)) {
    throw new Error(
      t("The server connection artifact has incomplete identity data."),
    );
  }

  if (connectionArtifactKind === "domain") {
    if (
      uri.hostname !== "connect" ||
      keys.sort().join(",") !== "id,origin,trust,v" ||
      params.get("trust") !== "platform" ||
      !isCanonicalHttpsOrigin(origin, false)
    ) {
      throw new Error(t("The public server connection artifact is malformed."));
    }
    return { origin, installationId, trust: "platform" };
  }

  if (connectionArtifactKind === "pairing") {
    const caDer = params.get("ca_der");
    const caSha256 = params.get("ca_sha256");
    if (
      uri.hostname !== "pair" ||
      keys.sort().join(",") !== "ca_der,ca_sha256,id,origin,v" ||
      caDer === null ||
      caSha256 === null ||
      !/^[A-Za-z0-9_-]+$/.test(caDer) ||
      !/^[A-Za-z0-9_-]{43}$/.test(caSha256) ||
      !isCanonicalHttpsOrigin(origin, true)
    ) {
      throw new Error(t("The private server pairing artifact is malformed."));
    }
    return { origin, installationId, trust: "private_ca", caDer, caSha256 };
  }
  throw new Error(t("The server connection identity is unavailable."));
}

export function buildSignInGrant(
  material: PairingTrustMaterial,
  response: PairingGrantIssueResponse,
  fallback: { accountName: string; workspaceName: string },
  now: number,
): SignInGrantState {
  const grant = response.grant;
  if (!/^[A-Za-z0-9_-]{24,512}$/.test(grant)) {
    throw new Error(t("The server returned an invalid sign-in grant."));
  }
  if (
    response.installation_id &&
    response.installation_id !== material.installationId
  ) {
    throw new Error(
      t("The server identity changed while issuing the sign-in grant."),
    );
  }
  if (
    response.canonical_origin &&
    response.canonical_origin !== material.origin
  ) {
    throw new Error(
      t("The server origin changed while issuing the sign-in grant."),
    );
  }
  if (!response.id || !isUuid(response.id)) {
    throw new Error(t("The server returned an invalid sign-in grant ID."));
  }
  const expiresAt = Date.parse(response.expires_at);
  if (!Number.isFinite(expiresAt) || expiresAt <= now) {
    throw new Error(t("The server returned an expired sign-in grant."));
  }
  const accountName =
    response.account_display_name?.trim() ||
    response.account?.display_name?.trim() ||
    response.account?.email?.trim() ||
    fallback.accountName;
  const workspaceName =
    response.workspace_name?.trim() ||
    response.workspace?.name?.trim() ||
    fallback.workspaceName;
  if (!accountName || !workspaceName) {
    throw new Error(t("The server returned incomplete sign-in identity data."));
  }

  const params = new URLSearchParams();
  params.set("v", "1");
  params.set("origin", material.origin);
  params.set("id", material.installationId);
  params.set("trust", material.trust);
  params.set("grant", grant);
  params.set("account", accountName);
  params.set("workspace", workspaceName);
  if (material.trust === "private_ca") {
    params.set("ca_der", material.caDer ?? "");
    params.set("ca_sha256", material.caSha256 ?? "");
  }
  const uri = `pandary://signin/?${params.toString()}`;
  if (new TextEncoder().encode(uri).byteLength > 16 * 1024) {
    throw new Error(t("The sign-in QR is too large to display safely."));
  }
  return {
    id: response.id,
    grant: response.grant,
    expiresAt: response.expires_at,
    accountName,
    workspaceName,
    uri,
  };
}

export function signInSecondsRemaining(
  expiresAt: string | null,
  now: number,
): number {
  return expiresAt === null
    ? 0
    : Math.max(0, Math.ceil((Date.parse(expiresAt) - now) / 1000));
}
