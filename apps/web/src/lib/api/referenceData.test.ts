// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "./client";
import { referenceData } from "./referenceData";

afterEach(() => {
  vi.unstubAllGlobals();
  document.cookie = "pandary_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT";
});

describe("reference data cache", () => {
  let reads: string[];
  beforeEach(() => {
    reads = [];
    document.cookie = "pandary_csrf=session-one";
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string) => {
        reads.push(path);
        return new Response(
          JSON.stringify([{ key: "item", read: reads.length }]),
          {
            status: 200,
            headers: { "Content-Type": "application/json" },
          },
        );
      }),
    );
  });

  it("reads once per session and hands each caller its own copy", async () => {
    const first = await referenceData<Array<{ key: string }>>("/nodes/kinds");
    first[0].key = "changed by a caller";
    const second = await referenceData<Array<{ key: string }>>("/nodes/kinds");
    expect(second[0].key).toBe("item");
    expect(reads).toEqual(["/api/v1/nodes/kinds"]);
  });

  it("reads again after a write to the definitions, even a failed one", async () => {
    await referenceData("/nodes/kinds");
    await api("/metadata/categories", { method: "POST", json: {} });
    await referenceData("/nodes/kinds");
    expect(reads.filter((path) => path === "/api/v1/nodes/kinds")).toHaveLength(
      2,
    );
  });

  it("keeps its copy across unrelated record writes", async () => {
    await referenceData("/nodes/kinds");
    await api("/nodes/record-1", { method: "PATCH", json: {} });
    await referenceData("/nodes/kinds");
    expect(reads.filter((path) => path === "/api/v1/nodes/kinds")).toHaveLength(
      1,
    );
  });

  it("reads again when the session changes", async () => {
    await referenceData("/nodes/kinds");
    document.cookie = "pandary_csrf=session-two";
    await referenceData("/nodes/kinds");
    expect(reads).toHaveLength(2);
  });
});
