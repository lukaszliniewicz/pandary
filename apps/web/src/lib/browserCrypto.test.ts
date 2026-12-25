import { afterEach, describe, expect, it, vi } from "vitest";

import { newUuid, sha256Hex } from "./browserCrypto";

afterEach(() => vi.unstubAllGlobals());

describe("browser crypto compatibility", () => {
  it("creates a valid UUID v4 when secure-context crypto is unavailable", () => {
    vi.stubGlobal("crypto", undefined);

    expect(newUuid()).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
    );
  });

  it("calculates SHA-256 when SubtleCrypto is unavailable", async () => {
    vi.stubGlobal("crypto", undefined);

    const digest = await sha256Hex(new Blob(["abc"]));

    expect(digest).toBe(
      "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
    );
  });
});
