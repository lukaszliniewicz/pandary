import { describe, expect, it } from "vitest";

import { correctionValue, reclassificationDiff } from "./reclassification";

describe("reclassificationDiff", () => {
  it("marks a missing candidate value as omitted and keeps the baseline value", () => {
    const diff = reclassificationDiff({
      baseline_snapshot: {
        node: {
          provisional_name: "Power bank",
          description: "A white battery pack",
        },
        attributes: [{ key: "colour", value: "white" }],
        taxonomy: [{ display_name: "Electronics" }],
        tags: [{ name: "battery" }],
      },
      candidate_snapshot: {
        proposed_values: {
          title: { value: "Bluetooth printer" },
          tags: ["thermal"],
        },
        present: { field_keys: ["title"], tag_names: ["thermal"] },
      },
    });

    expect(diff.fields.find((entry) => entry.key === "title")).toMatchObject({
      state: "changed",
      before: "Power bank",
      candidate: "Bluetooth printer",
    });
    expect(
      diff.fields.find((entry) => entry.key === "description"),
    ).toMatchObject({
      state: "omitted",
      before: "A white battery pack",
      candidate: "A white battery pack",
    });
    expect(diff.attributes[0]).toMatchObject({
      key: "colour",
      state: "omitted",
      candidate: "white",
    });
    expect(diff.taxonomy).toMatchObject({
      state: "omitted",
      candidate: ["Electronics"],
    });
    expect(diff.tags).toMatchObject({
      state: "changed",
      candidate: ["thermal"],
    });
  });

  it("distinguishes added, changed, and unchanged values", () => {
    const diff = reclassificationDiff({
      baseline_snapshot: {
        node: { provisional_name: "Printer", description: null },
        attributes: [{ key: "colour", value: "white" }],
      },
      candidate_snapshot: {
        proposed_values: {
          title: "Printer",
          description: "Small thermal printer",
          attributes: [
            { key: "colour", value: "black" },
            { key: "connection", value: "Bluetooth" },
          ],
        },
        present: {
          field_keys: ["title", "description"],
          attribute_keys: ["colour", "connection"],
          taxonomy_paths: [],
          tag_names: [],
        },
      },
    });

    expect(diff.fields.find((entry) => entry.key === "title")?.state).toBe(
      "unchanged",
    );
    expect(
      diff.fields.find((entry) => entry.key === "description")?.state,
    ).toBe("added");
    expect(diff.attributes.find((entry) => entry.key === "colour")?.state).toBe(
      "changed",
    );
    expect(
      diff.attributes.find((entry) => entry.key === "connection")?.state,
    ).toBe("added");
    expect(correctionValue(["Electronics", "Printers"])).toBe(
      "Electronics, Printers",
    );
  });
});
