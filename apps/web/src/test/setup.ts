import { afterEach } from "vitest";

// Dates and numbers follow the reader's region, so the tests settle on one.
if (typeof navigator !== "undefined")
  Object.defineProperty(navigator, "languages", {
    configurable: true,
    value: ["en-GB"],
  });

// Module state such as the reference data cache must not carry between tests.
// Tests without a DOM environment have no window and no such state.
afterEach(() => {
  if (typeof window !== "undefined")
    window.dispatchEvent(new Event("pandary:reference-invalidate"));
});
