import { describe, expect, it } from "vitest";

import type { CatalogueResult, EarlierPart, FittedPart } from "$lib/api/types";
import {
  fitCommand,
  partFate,
  partOf,
  partPeriod,
  pickedRecord,
  takeApartCommands,
} from "./parts";

const step = (id: string, name: string, code: string | null = null) => ({
  id,
  name,
  kind_key: "item",
  code,
});
const result = (values: Partial<CatalogueResult>): CatalogueResult =>
  ({
    id: "board",
    parent_id: "sensor",
    title: "ESP32",
    kind: { key: "item", display_name: "Item" },
    representative_media_id: null,
    attributes: {},
    breadcrumb: [
      step("room", "Living room"),
      step("sensor", "Sensor", "7"),
      step("board", "ESP32"),
    ],
    ...values,
  }) as CatalogueResult;
const part = (values: Partial<FittedPart>): FittedPart => ({
  id: "board",
  title: "ESP32",
  kind_key: "item",
  code: null,
  version: 3,
  representative_media_id: null,
  part_count: 0,
  fitted_at: "2026-02-03T10:00:00Z",
  kept_before: { id: "box", title: "Electronics 1" },
  ...values,
});
const earlier = (values: Partial<EarlierPart>): EarlierPart => ({
  ...part({}),
  left_at: "2026-12-24T10:00:00Z",
  left_as: null,
  now_in: null,
  archived: false,
  ...values,
});

describe("where a part is", () => {
  it("names the thing first, then where that is", () => {
    expect(partOf(result({ is_part: true }))).toBe(
      "Part of Sensor #7, in Living room",
    );
    expect(
      partOf(
        result({
          is_part: true,
          breadcrumb: [step("sensor", "Sensor"), step("board", "ESP32")],
        }),
      ),
    ).toBe("Part of Sensor");
    expect(partOf(result({}))).toBeNull();
  });

  it("offers a record by its place, without its own name", () => {
    expect(pickedRecord(result({})).place).toBe("Living room / Sensor #7");
    expect(pickedRecord(result({ breadcrumb: [step("x", "X")] })).place).toBe(
      "Loose / unassigned",
    );
  });
});

describe("fitting", () => {
  it("takes one of a lot, and moves a single thing", () => {
    const lot = pickedRecord(result({ quantity: 8 }));
    expect(fitCommand(lot, "sensor")).toEqual({
      op: "take",
      count: 1,
      node: "board",
      to: "sensor",
      as_part: true,
    });
    for (const quantity of [undefined, null, 0, 1])
      expect(fitCommand(pickedRecord(result({ quantity })), "x").op).toBe(
        "move",
      );
  });

  it("checks the version only of a record that was read", () => {
    expect(fitCommand({ id: "a", quantity: 1, version: 4 }, "b")).toEqual({
      op: "move",
      node: "a",
      to: "b",
      as_part: true,
      expected_version: 4,
    });
  });
});

it("takes a thing apart before archiving it", () => {
  const parts = [part({}), part({ id: "dht", version: 5, kept_before: null })];
  const whole = { id: "sensor", version: 9 };
  expect(
    takeApartCommands(whole, parts, true).map((command) => [
      command.op,
      "node" in command && command.node,
      "to" in command ? command.to : undefined,
      "expected_version" in command && command.expected_version,
    ]),
  ).toEqual([
    ["move", "board", "box", 3],
    ["move", "dht", null, 5],
    ["archive", "sensor", undefined, 9],
  ]);
  expect(takeApartCommands(whole, parts, false)).toHaveLength(2);
});

describe("the history of a part", () => {
  it("says since when, or from when to when", () => {
    expect(partPeriod(part({}))).toBe("Since 3 Feb 2026");
    expect(partPeriod(earlier({}))).toBe("3 Feb 2026 to 24 Dec 2026");
    expect(partPeriod(earlier({ fitted_at: "2026-12-24T09:00:00Z" }))).toBe(
      "24 Dec 2026",
    );
    expect(partPeriod(part({ fitted_at: null }))).toBe("");
  });

  it("says what became of it", () => {
    expect(partFate(earlier({ archived: true, left_as: "worn_out" }))).toBe(
      "worn out",
    );
    expect(partFate(earlier({ archived: true }))).toBe("archived");
    expect(
      partFate(earlier({ now_in: { id: "box", title: "Electronics 1" } })),
    ).toBe("now in Electronics 1");
    expect(partFate(earlier({}))).toBe("now loose");
  });
});
