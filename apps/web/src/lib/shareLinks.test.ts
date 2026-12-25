import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "$lib/api/client";
import type { ShareLink } from "$lib/api/types";
import {
  openShare,
  openSharedPhoto,
  sharedBookText,
  sharedText,
  shareOpened,
  shareSecret,
  shareUntil,
} from "./shareLinks";

const secret = "A".repeat(43);
const signal = new AbortController().signal;

afterEach(() => vi.unstubAllGlobals());

describe("what a visitor reads with", () => {
  it("takes the secret from the fragment and refuses anything else", () => {
    expect(shareSecret(`#${secret}`)).toBe(secret);
    for (const hash of ["", "#", "#top", `#${secret}/../auth`, "#token=abc"])
      expect(shareSecret(hash)).toBeNull();
  });

  it("sends it in a header, without the visitor's own sign-in", async () => {
    const fetchMock = vi.fn<typeof fetch>(async () =>
      Response.json({ title: "Drill" }),
    );
    vi.stubGlobal("fetch", fetchMock);
    await openShare(secret, signal);
    const [address, options] = fetchMock.mock.calls[0]!;
    expect(address).toBe("/api/v1/shared");
    expect(options).toMatchObject({
      headers: { Authorization: `Pandary-Share ${secret}` },
      credentials: "omit",
      referrerPolicy: "no-referrer",
    });
  });

  it("waits for a photo that is being prepared, and no longer than that", async () => {
    const answers = [503, 503, 200];
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("photo", { status: answers.shift() })),
    );
    expect(await (await openSharedPhoto(secret, 1, signal, 0)).text()).toBe(
      "photo",
    );
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("", { status: 404 })),
    );
    await expect(openSharedPhoto(secret, 1, signal, 0)).rejects.toBeInstanceOf(
      ApiError,
    );
    const never = vi.fn(async () => new Response("", { status: 503 }));
    vi.stubGlobal("fetch", never);
    await expect(openSharedPhoto(secret, 1, signal, 0)).rejects.toThrow();
    expect(never).toHaveBeenCalledTimes(20);
  });
});

describe("wording", () => {
  it("names the hour only when the end is close", () => {
    const now = new Date("2026-12-24T12:00:00").getTime();
    expect(shareUntil("2026-12-31T12:00:00", now)).toBe("31 December 2026");
    expect(shareUntil("2026-12-25T12:05:00", now)).toBe(
      "25 December 2026, 12:05",
    );
  });

  it("says how often a link was opened", () => {
    const link = { opened_count: 0, last_opened_at: null } as ShareLink;
    const last_opened_at = "2026-12-24T09:00:00";
    expect(shareOpened(link)).toBe("Not opened yet");
    expect(shareOpened({ ...link, opened_count: 1, last_opened_at })).toBe(
      "Opened once, on 24 December 2026",
    );
    expect(shareOpened({ ...link, opened_count: 3, last_opened_at })).toBe(
      "Opened 3 times, last on 24 December 2026",
    );
  });

  it("reads dates and books as people write them", () => {
    expect(sharedText({ value_type: "date", text: "2027-03-01" })).toBe(
      "1 March 2027",
    );
    expect(sharedText({ value_type: "date", text: "Spring" })).toBe("Spring");
    expect(sharedText({ value_type: "text", text: "2027-03-01" })).toBe(
      "2027-03-01",
    );
    expect(
      sharedBookText({
        subtitle: null,
        authors: ["Ursula K. Le Guin"],
        publisher: "Gollancz",
        published: "2002",
        isbn: "9780575073746",
      }),
    ).toBe("Ursula K. Le Guin, Gollancz, 2002, ISBN 9780575073746");
  });
});
