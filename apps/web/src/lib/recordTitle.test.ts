import { describe, expect, it } from "vitest";
import { recordTitle } from "./recordTitle";

describe("recordTitle", () => {
  it("shows the resolved title, trimmed", () => {
    expect(recordTitle("  Desk lamp ", "Item")).toBe("Desk lamp");
  });

  it("names an untitled record by its kind", () => {
    expect(recordTitle(null, "Box")).toBe("Unnamed (Box)");
    expect(recordTitle("   ", "item")).toBe("Unnamed (item)");
    expect(recordTitle(undefined, undefined)).toBe("Unnamed (Item)");
  });
});
