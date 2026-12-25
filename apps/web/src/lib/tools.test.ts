import { describe, expect, it } from "vitest";

import type { ToolConnection } from "$lib/api/types";
import { toolConnectionChanges } from "./tools";

const connection = {
  display_name: "Books",
  lifecycle_state: "draft",
  endpoint: null,
  options: {},
  rate_limits: { requests_per_minute: 60, concurrency_limit: 2 },
  cache_policy: {
    enabled: true,
    ttl_seconds: 5000,
    stale_if_error_seconds: 7200,
  },
} as unknown as ToolConnection;
const form = {
  name: "Books",
  endpoint: "",
  contact: "",
  readerEndpoint: "",
  requestsPerMinute: 60,
  concurrencyLimit: 2,
  cacheEnabled: true,
  cacheTtlHours: 5000 / 3600,
  staleIfErrorHours: 2,
};

describe("toolConnectionChanges", () => {
  it("sends nothing for an untouched form, even when hours are not whole", () => {
    expect(toolConnectionChanges(connection, form)).toEqual({});
  });

  it("sends only the name of an active connection", () => {
    expect(
      toolConnectionChanges(
        { ...connection, lifecycle_state: "active", rate_limits: {} },
        { ...form, name: " Library " },
      ),
    ).toEqual({ display_name: "Library" });
  });
});
