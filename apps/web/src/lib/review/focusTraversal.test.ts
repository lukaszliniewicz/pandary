import { describe, expect, it } from "vitest";

import { focusInboxPath, focusTotalLabel } from "./focusTraversal.svelte";

describe("focusInboxPath", () => {
  it("adds the cursor only after the first page", () => {
    expect(focusInboxPath("later", null)).toBe(
      "/review/focus?filter=later&limit=20",
    );
    expect(focusInboxPath("needs_review", "a+b=")).toBe(
      "/review/focus?filter=needs_review&limit=20&cursor=a%2Bb%3D",
    );
  });
});

describe("focusTotalLabel", () => {
  it("prefers the server total and never shows fewer than are loaded", () => {
    expect(focusTotalLabel(20, 87, true)).toBe("87");
    expect(focusTotalLabel(21, 20, false)).toBe("21");
  });

  it("marks an open-ended count when the total is unknown", () => {
    expect(focusTotalLabel(20, null, true)).toBe("20+");
    expect(focusTotalLabel(7, null, false)).toBe("7");
  });
});
