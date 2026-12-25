// @vitest-environment jsdom

import { cleanup, render, screen } from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { NodeDetail } from "$lib/api/types";
import LineageHistory from "./LineageHistory.svelte";

vi.mock("$app/paths", () => ({ resolve: (path: string) => path }));

afterEach(cleanup);

const snapshot = { kind_key: "item", title: "Brass desk lamp", version: 3 };

function event(
  event_type: "split" | "crop",
): NodeDetail["lineage_events"][number] {
  return {
    id: `event-${event_type}`,
    event_type,
    occurred_at: "2026-12-20T10:00:00Z",
    detail: {},
    members:
      event_type === "crop"
        ? [
            { node_id: "record-1", role: "source", position: 0, snapshot },
            { node_id: "record-1", role: "result", position: 0, snapshot },
          ]
        : [
            { node_id: "record-1", role: "source", position: 0, snapshot },
            { node_id: "record-2", role: "result", position: 0, snapshot },
          ],
  };
}

describe("LineageHistory", () => {
  it("names a crop as a cover crop without listing the record twice", () => {
    render(LineageHistory, {
      props: { events: [event("crop")], nodeId: "record-1", display: String },
    });

    expect(
      screen.getByRole("heading", {
        name: "A photo was cropped for the cover",
      }),
    ).toBeTruthy();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("still lists the records of a split", () => {
    render(LineageHistory, {
      props: { events: [event("split")], nodeId: "record-1", display: String },
    });

    expect(
      screen.getByRole("heading", { name: "One record became several" }),
    ).toBeTruthy();
    expect(screen.getAllByRole("link")).toHaveLength(2);
  });
});
