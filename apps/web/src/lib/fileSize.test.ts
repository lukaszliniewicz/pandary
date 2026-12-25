import { describe, expect, it } from "vitest";
import { fileSize } from "./fileSize";

describe("fileSize", () => {
  it.each([
    [0, "0 bytes"],
    [1, "1 byte"],
    [999, "999 bytes"],
    [1_000, "1 kB"],
    [739_600, "740 kB"],
    [999_600, "1 MB"],
    [2_522_000_000, "2.5 GB"],
    [25_000_000_000, "25 GB"],
  ])("shows %d as %s", (bytes, text) => {
    expect(fileSize(bytes)).toBe(text);
  });
});
