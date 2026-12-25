import { describe, expect, it } from "vitest";

import {
  createDomainConnectQrUri,
  DOMAIN_CONNECT_QR_TRUST,
  DOMAIN_CONNECT_QR_VERSION,
} from "./domainConnectQr";

const ORIGIN = "https://pandary.example.test";
const INSTANCE_ID = "018f159f-7ce2-7dc1-b15e-4c4f96a20613";

describe("public domain connection QR", () => {
  it("contains only the versioned public identity and platform trust marker", () => {
    const result = createDomainConnectQrUri(ORIGIN, INSTANCE_ID);

    expect(result).toBe(
      `pandary://connect/?v=${DOMAIN_CONNECT_QR_VERSION}&origin=${encodeURIComponent(ORIGIN)}&id=${INSTANCE_ID}&trust=${DOMAIN_CONNECT_QR_TRUST}`,
    );
    expect(result).not.toMatch(/password|token|secret|ca_/i);
  });

  it.each([
    ["private .local origin", "https://pandary.example.local", INSTANCE_ID],
    ["IP origin", "https://192.168.1.10", INSTANCE_ID],
    ["noncanonical slash", `${ORIGIN}/`, INSTANCE_ID],
    ["explicit port", "https://pandary.example.test:443", INSTANCE_ID],
    ["uppercase hostname", "https://Pandary.example.test", INSTANCE_ID],
    ["origin query", `${ORIGIN}?next=bad`, INSTANCE_ID],
    ["bad installation ID", ORIGIN, "not-a-uuid"],
  ])("rejects %s", (_label, origin, installationId) => {
    expect(createDomainConnectQrUri(origin, installationId)).toBeNull();
  });
});
