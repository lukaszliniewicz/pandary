import { expect, it } from "vitest";
import type { Collection, NodeCollection } from "$lib/api/types";
import {
  activeIds,
  canonicalIds,
  selectableCollections,
} from "./collectionMembership";
const accepted: NodeCollection = {
  id: "one",
  display_name: "One",
  normalized_name: "one",
  revision: 1,
  archived_at: null,
};
it("canonicalizes exact set identity without mutating the supplied draft", () => {
  const ids = ["two", "one", "two"];
  expect(canonicalIds(ids)).toEqual(["one", "two"]);
  expect(ids).toEqual(["two", "one", "two"]);
  expect(
    activeIds([accepted, { ...accepted, id: "old", archived_at: "yesterday" }]),
  ).toEqual(["one"]);
});
it("prefers loaded active metadata and keeps accepted fallback options without archived history", () => {
  const loaded: Collection = {
    ...accepted,
    display_name: "Current one",
    member_count: 5,
    created_at: "today",
    updated_at: "today",
  };
  expect(
    selectableCollections(
      [loaded],
      [
        accepted,
        { ...accepted, id: "two", display_name: "Two" },
        { ...accepted, id: "old", archived_at: "yesterday" },
      ],
    ),
  ).toEqual([
    loaded,
    { ...accepted, id: "two", display_name: "Two", member_count: 0 },
  ]);
});
