export const DOMAIN_CONNECT_QR_VERSION = "1";
export const DOMAIN_CONNECT_QR_TRUST = "platform";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const DNS_LABEL = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;

/**
 * Encodes only a public domain's stable identity. It is deliberately not an
 * authentication artifact: Android still validates platform PKI and probes
 * the exact origin/instance before it can offer sign-in.
 */
export function createDomainConnectQrUri(
  origin: string,
  installationId: string,
): string | null {
  if (!isCanonicalPublicDnsHttpsOrigin(origin) || !UUID.test(installationId)) {
    return null;
  }
  const params = new URLSearchParams({
    v: DOMAIN_CONNECT_QR_VERSION,
    origin,
    id: installationId,
    trust: DOMAIN_CONNECT_QR_TRUST,
  });
  return `pandary://connect/?${params}`;
}

function isCanonicalPublicDnsHttpsOrigin(origin: string): boolean {
  let url: URL;
  try {
    url = new URL(origin);
  } catch {
    return false;
  }
  if (
    url.protocol !== "https:" ||
    url.username !== "" ||
    url.password !== "" ||
    url.port !== "" ||
    url.pathname !== "/" ||
    url.search !== "" ||
    url.hash !== "" ||
    url.origin !== origin
  ) {
    return false;
  }
  const hostname = url.hostname;
  if (
    hostname.length > 253 ||
    hostname.endsWith(".local") ||
    !hostname.includes(".") ||
    hostname.split(".").every((label) => /^\d+$/.test(label)) ||
    hostname.split(".").some((label) => !DNS_LABEL.test(label))
  ) {
    return false;
  }
  return true;
}
