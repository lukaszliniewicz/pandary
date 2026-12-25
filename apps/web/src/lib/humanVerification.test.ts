// @vitest-environment jsdom

import { afterEach, describe, expect, it } from "vitest";

import { loadTurnstile, verificationCode } from "./humanVerification";

describe("verification error codes", () => {
  it("reads the code from a FastAPI error body", () => {
    expect(
      verificationCode({
        detail: { code: "verification_required", provider: "turnstile" },
      }),
    ).toBe("verification_required");
    expect(verificationCode({ detail: "Invalid credentials" })).toBeNull();
    expect(verificationCode({ detail: { code: "version_conflict" } })).toBe(
      null,
    );
    expect(verificationCode(null)).toBeNull();
  });
});

describe("Turnstile loading", () => {
  afterEach(() => {
    document.head.innerHTML = "";
    delete (window as { turnstile?: unknown }).turnstile;
  });

  it("adds Cloudflare's script once and forgets a failed load", async () => {
    const first = loadTurnstile();
    const second = loadTurnstile();
    const scripts = document.head.querySelectorAll("script");
    expect(scripts).toHaveLength(1);
    expect(scripts[0]?.src).toBe(
      "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit",
    );

    scripts[0]?.dispatchEvent(new Event("error"));
    await expect(first).rejects.toThrow("could not load");
    await expect(second).rejects.toThrow("could not load");
    expect(document.head.querySelector("script")).toBeNull();

    const retried = loadTurnstile();
    const turnstile = { render: () => "id", reset: () => {}, remove: () => {} };
    (window as { turnstile?: unknown }).turnstile = turnstile;
    document.head.querySelector("script")?.dispatchEvent(new Event("load"));
    await expect(retried).resolves.toBe(turnstile);
  });
});
