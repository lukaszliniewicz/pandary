import { i18n } from "@lingui/core";
import { afterEach, describe, expect, it } from "vitest";
import { rich, t, tc } from "./index";

afterEach(() => i18n.activate("en", "en-GB"));

describe("texts", () => {
  it("fills in values and plurals in English without a catalogue", () => {
    expect(t("Move “{title}” to Trash?", { title: "{Lamp}" })).toBe(
      "Move “{Lamp}” to Trash?",
    );
    const photos = "{count, plural, one {# photo} other {# photos}}";
    expect([1, 2].map((count) => t(photos, { count }))).toEqual([
      "1 photo",
      "2 photos",
    ]);
  });

  it("shows the English word, not its context, while a translation is missing", () => {
    i18n.load("pl", { "verb|Open": "verb|Open", "state|Open": "Otwarte" });
    i18n.activate("pl");
    expect(tc("verb", "Open")).toBe("Open");
    expect(tc("state", "Open")).toBe("Otwarte");
  });

  it("never reads a value as markup", () => {
    expect(rich("Delete <b>{name}</b>?", { name: "<b>x</b>" })).toEqual([
      "Delete ",
      { tag: "b", text: "<b>x</b>" },
      "?",
    ]);
  });
});
