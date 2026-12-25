import { describe, expect, it } from "vitest";

import {
  fetchPublicPairingUri,
  MAX_PUBLIC_PAIRING_URI_BYTES,
} from "./helpPairingQr";

describe("public Help pairing URI", () => {
  it("accepts a bounded Pandary pairing URI", async () => {
    const result = await fetchPublicPairingUri(
      async () =>
        new Response("pandary://pair/?v=1&origin=https%3A%2F%2Fpandary.local", {
          status: 200,
          headers: { "content-type": "text/plain; charset=utf-8" },
        }),
    );

    expect(result).toBe(
      "pandary://pair/?v=1&origin=https%3A%2F%2Fpandary.local",
    );
  });

  it("rejects an otherwise successful response without the exact pairing prefix", async () => {
    const result = await fetchPublicPairingUri(
      async () =>
        new Response(" https://attacker.example.test", {
          status: 200,
          headers: { "content-type": "text/plain" },
        }),
    );

    expect(result).toBeNull();
  });

  it("fails gracefully for unavailable and overlong public artifacts", async () => {
    const unavailable = await fetchPublicPairingUri(
      async () => new Response(null, { status: 404 }),
    );
    const overlong = await fetchPublicPairingUri(
      async () =>
        new Response(
          `pandary://pair/${"x".repeat(MAX_PUBLIC_PAIRING_URI_BYTES)}`,
          {
            status: 200,
            headers: { "content-type": "text/plain" },
          },
        ),
    );

    expect(unavailable).toBeNull();
    expect(overlong).toBeNull();
  });
});
