import { describe, expect, it } from "vitest";
import {
  breadcrumbPartLabel,
  codeSubstitutionNotice,
  formatBreadcrumb,
  formatCode,
  normalizeCodeInput,
  withCode,
} from "./recordCodes";

describe("record code display", () => {
  it("prefixes a code with a hash and shows nothing without one", () => {
    expect(formatCode("12")).toBe("#12");
    expect(formatCode("spare_cables")).toBe("#spare_cables");
    expect(formatCode(null)).toBe("");
    expect(formatCode(undefined)).toBe("");
    expect(formatCode("  ")).toBe("");
    expect(withCode("Blue box", "12")).toBe("Blue box #12");
    expect(withCode("Blue box", null)).toBe("Blue box");
  });

  it("appends codes to the breadcrumb parts that have one", () => {
    const parts = [
      { id: "home", name: "Home", kind_key: "place" },
      { id: "shelf", name: null, kind_key: "shelf", code: "shelf_1" },
      { id: "box", name: "Cables", kind_key: "box", code: "12" },
    ];
    expect(breadcrumbPartLabel(parts[1]!)).toBe("shelf #shelf_1");
    expect(formatBreadcrumb(parts)).toBe("Home / shelf #shelf_1 / Cables #12");
    expect(formatBreadcrumb([])).toBe("Loose / unassigned");
    expect(formatBreadcrumb([], "Top level")).toBe("Top level");
  });
});

describe("record code substitution notice", () => {
  it("explains a suffix added because the typed code was taken", () => {
    expect(codeSubstitutionNotice("spare_cables", "spare_cables2")).toBe(
      "spare_cables was taken, so this record is spare_cables2.",
    );
    expect(codeSubstitutionNotice("box 2", "box_2_2", "place")).toBe(
      "box_2 was taken, so this place is box_2_2.",
    );
  });

  it("stays quiet when only case or whitespace normalisation differs", () => {
    expect(normalizeCodeInput("  spare   cables ")).toBe("spare_cables");
    expect(codeSubstitutionNotice("Spare cables", "spare_cables")).toBeNull();
    expect(codeSubstitutionNotice("BOX", "box")).toBeNull();
    expect(codeSubstitutionNotice("12", null)).toBeNull();
    expect(codeSubstitutionNotice("", "12")).toBeNull();
  });
});
