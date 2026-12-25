import { describe, expect, it } from "vitest";
import {
  bookEvidenceLink,
  bookLookup,
  editionDraft,
  editionPatch,
  type Edition,
} from "./bookMetadata";
describe("Book request boundaries", () => {
  it("preserves reviewed credits and identifiers on unrelated edition edits", () => {
    const edition: Edition = {
      id: "edition",
      version: 3,
      title: "Collected essays",
      subtitle: null,
      work_title: null,
      edition_statement: null,
      languages: ["en", "pl"],
      publisher: "Small Press",
      publication_date_text: "1969",
      page_count: null,
      physical_format: null,
      series: null,
      series_volume: null,
      description: null,
      subjects: [],
      contributors: [
        { name: "A. Writer", role: "author", credited_as: "A Writer" },
        { name: "B. Editor", role: "editor", credited_as: null },
        {
          name: "C. Translator",
          role: "translator",
          credited_as: "Translated by C.",
        },
      ],
      identifiers: [{ scheme: "isbn_13", value: "9780441478125" }],
      cover_references: [],
      metadata_state: "complete",
    };
    const draft = editionDraft(edition);
    draft.publisher = "Corrected Press";
    const patch = editionPatch(edition.version, draft, edition);
    expect(patch).not.toHaveProperty("contributors");
    expect(patch).not.toHaveProperty("identifiers");
    expect(patch.publication_date_text).toBe("1969");
    expect(patch.languages).toEqual(["en", "pl"]);
    draft.contributors += "\neditor | D. Editor";
    expect(editionPatch(3, draft, edition).contributors).toEqual([
      ...edition.contributors,
      { name: "D. Editor", role: "editor", credited_as: null },
    ]);
    draft.identifiers = "isbn_13 without separator";
    expect(() => editionPatch(3, draft, edition)).toThrow(/separator/);
  });
  it("keeps encoded lookup and tool arguments consistent, with ISBN precedence", () => {
    const isbn = bookLookup(" 9781234567897 ", "ignored", " A & B ");
    expect(isbn.arguments).toEqual({
      isbn: "9781234567897",
      title: null,
      author: "A & B",
      limit: 12,
    });
    expect(Object.fromEntries(new URLSearchParams(isbn.query))).toEqual({
      isbn: "9781234567897",
      author: "A & B",
      limit: "12",
    });
    const title = bookLookup("", " Collected / essays? ", "");
    expect(title.arguments).toEqual({
      isbn: null,
      title: "Collected / essays?",
      author: null,
      limit: 12,
    });
    expect(new URLSearchParams(title.query).get("title")).toBe(
      "Collected / essays?",
    );
  });
  it("allows absolute HTTP(S) evidence and preserves encoded paths, queries and fragments", () => {
    for (const value of [
      "https://example.test/book%20one?q=a%26b#source",
      "http://example.test/book",
    ]) {
      const link = bookEvidenceLink(value);
      expect(link && link.protocol + link.target).toBe(value);
    }
    for (const value of [
      null,
      "/relative",
      "javascript:alert(1)",
      "data:text/html,hello",
      "not a URL",
    ])
      expect(bookEvidenceLink(value)).toBeNull();
  });
});
