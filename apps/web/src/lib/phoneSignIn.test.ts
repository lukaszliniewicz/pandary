import { describe, expect, it } from "vitest";
import { createDomainConnectQrUri } from "./domainConnectQr";
import {
  buildSignInGrant,
  parseConnectionTrustMaterial,
  signInSecondsRemaining,
  formatCountdown,
} from "./phoneSignIn";
const id = "018f159f-7ce2-7dc1-b15e-4c4f96a20613";
const origin = "https://pandary.example.test";
const now = Date.parse("2026-10-06T10:00:00Z");
const response = {
  id,
  grant: "grant_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890",
  expires_at: new Date(now + 90_000).toISOString(),
  installation_id: id,
  canonical_origin: origin,
};
const fallback = { accountName: "Field & Owner", workspaceName: "Field Lab" };
const material = () =>
  parseConnectionTrustMaterial(createDomainConnectQrUri(origin, id), "domain");
describe("Phone sign-in boundaries", () => {
  it("uses one identity for the modal and URI, preserving encoded fields", () => {
    const state = buildSignInGrant(material(), response, fallback, now);
    const uri = new URL(state.uri);
    expect(state.accountName).toBe(fallback.accountName);
    expect(uri.searchParams.get("account")).toBe(state.accountName);
    expect(uri.searchParams.get("workspace")).toBe(state.workspaceName);
    expect(uri.searchParams.get("grant")).toBe(response.grant);
    expect([...uri.searchParams.keys()].sort()).toEqual([
      "account",
      "grant",
      "id",
      "origin",
      "trust",
      "v",
      "workspace",
    ]);
  });
  it("keeps private trust material exact and rejects incomplete or duplicated keys", () => {
    const privateUri = `pandary://pair/?v=1&origin=https%3A%2F%2Fpandary.local&id=${id}&ca_der=${"A".repeat(64)}&ca_sha256=${"B".repeat(43)}`;
    const trust = parseConnectionTrustMaterial(privateUri, "pairing");
    const state = buildSignInGrant(
      trust,
      { ...response, canonical_origin: "https://pandary.local" },
      fallback,
      now,
    );
    const params = new URL(state.uri).searchParams;
    expect(params.get("trust")).toBe("private_ca");
    expect(params.get("ca_der")).toBe("A".repeat(64));
    expect(params.get("ca_sha256")).toBe("B".repeat(43));
    expect(() =>
      parseConnectionTrustMaterial(privateUri + "&v=1", "pairing"),
    ).toThrow("malformed");
    expect(() =>
      parseConnectionTrustMaterial(
        privateUri.replace("&ca_sha256=" + "B".repeat(43), ""),
        "pairing",
      ),
    ).toThrow("malformed");
    expect(() => parseConnectionTrustMaterial(privateUri, "domain")).toThrow(
      "malformed",
    );
  });
  it("accepts canonical private-CA pairing origins without requiring .local", () => {
    const pairingUri = (pairingOrigin: string) => {
      const params = new URLSearchParams({
        v: "1",
        origin: pairingOrigin,
        id,
        ca_der: "A".repeat(64),
        ca_sha256: "B".repeat(43),
      });
      return `pandary://pair/?${params.toString()}`;
    };
    for (const pairingOrigin of [
      "https://192.168.1.10",
      "https://pandary.home.arpa",
    ]) {
      expect(
        parseConnectionTrustMaterial(pairingUri(pairingOrigin), "pairing"),
      ).toMatchObject({
        origin: pairingOrigin,
        installationId: id,
        trust: "private_ca",
      });
    }
    for (const invalid of [
      "http://192.168.1.10",
      "https://192.168.1.10/path",
      "https://user:secret@192.168.1.10",
      "https://192.168.1.10?x=1",
      "https://192.168.1.10#fragment",
      "https://192.168.1.10?",
      "https://192.168.1.10#",
      "https://192.168.1.10/",
      "https://192.168.1.10:443",
      "https://192.168.1.10:0",
      "https://Pandary.home.arpa",
      "https://pandary.home.arpa.",
      "https:pandary.home.arpa",
      "https:///pandary.home.arpa",
      "https://127.1",
    ]) {
      expect(() =>
        parseConnectionTrustMaterial(pairingUri(invalid), "pairing"),
      ).toThrow("malformed");
    }
  });
  it("rejects changed server identity, expired or malformed grants", () => {
    for (const patch of [
      { canonical_origin: "https://other.example.test" },
      { installation_id: "018f159f-7ce2-7dc1-b15e-4c4f96a20614" },
      { id: "invalid" },
      { grant: "short" },
      { expires_at: new Date(now).toISOString() },
      { expires_at: "invalid" },
    ])
      expect(() =>
        buildSignInGrant(material(), { ...response, ...patch }, fallback, now),
      ).toThrow();
  });
  it("bounds encoded URI bytes and rejects non-HTTPS or incomplete connection material", () => {
    expect(() =>
      buildSignInGrant(
        material(),
        response,
        { ...fallback, accountName: "長".repeat(6000) },
        now,
      ),
    ).toThrow("too large");
    const uri = createDomainConnectQrUri(origin, id)!;
    expect(() =>
      parseConnectionTrustMaterial(
        uri.replace("https%3A", "http%3A"),
        "domain",
      ),
    ).toThrow("malformed");
    expect(() => parseConnectionTrustMaterial(null, "unavailable")).toThrow(
      "no verified",
    );
  });
  it("counts down against supplied time, stops at zero and formats minutes", () => {
    expect(signInSecondsRemaining(response.expires_at, now)).toBe(90);
    expect(signInSecondsRemaining(response.expires_at, now + 89_001)).toBe(1);
    expect(signInSecondsRemaining(response.expires_at, now + 91_000)).toBe(0);
    expect(signInSecondsRemaining(null, now)).toBe(0);
    expect(formatCountdown(90)).toBe("1:30");
  });
});
