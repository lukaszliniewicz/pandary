// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { NodeDetail } from "$lib/api/types";
import BookPanel from "./BookPanel.svelte";

const { apiMock, notifyMock, ApiErrorMock } = vi.hoisted(() => {
  class ApiErrorMock extends Error {
    constructor(
      message: string,
      readonly status: number,
    ) {
      super(message);
    }
  }
  return { apiMock: vi.fn(), notifyMock: vi.fn(), ApiErrorMock };
});
vi.mock("$lib/api/client", () => ({ api: apiMock, ApiError: ApiErrorMock }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/browserCrypto", () => ({ newUuid: () => "edition-new" }));

const node: NodeDetail = {
  id: "copy-one",
  parent_id: null,
  kind: {
    id: "kind-book",
    key: "book",
    display_name: "Book",
    icon: null,
    suggests_children: false,
    label_by_default: false,
    usually_portable: true,
    is_structural: false,
  },
  provisional_name: "Rough book note",
  description: null,
  record_state: "ready",
  version: 4,
  properties: {},
  representative_media_id: null,
  representative_media_source: null,
  crop_derivative_status: null,
  breadcrumb: [],
  direct_child_count: 0,
  observations: [],
  attributes: [],
  taxons: [],
  tags: [],
  field_values: [],
  transcript_history_count: 0,
  transcript_history_truncated: false,
  transcript_history: [],
  labels: [],
  book: null,
  lineage_events: [],
  created_at: "2026-10-01",
  updated_at: "2026-10-01",
  archived_at: null,
};
const candidate = {
  title: "Collected essays",
  subtitle: "A selection",
  contributors: [{ name: "A. Author", role: "author" }],
  publisher: "Example Press",
  publication_date: { raw: "2001", year: 2001 },
  identifiers: [{ scheme: "isbn_13", value: "9781234567897" }],
  languages: ["en"],
  page_count: 240,
  description: "Collected writings.",
  subjects: ["History", "History"],
  cover_url: null,
  evidence: {
    source: "open_library",
    source_record_id: "OL123",
    source_url: "https://openlibrary.org/books/OL123",
    retrieved_at: "2026-10-01",
  },
  match_score: 0.9,
};
const edition = {
  id: "edition-new",
  version: 1,
  title: candidate.title,
  subtitle: candidate.subtitle,
  work_title: candidate.title,
  edition_statement: null,
  languages: candidate.languages,
  publisher: candidate.publisher,
  publication_date_text: "2001",
  page_count: 240,
  physical_format: "Paperback",
  series: "Essays",
  series_volume: null,
  description: candidate.description,
  subjects: candidate.subjects,
  contributors: candidate.contributors,
  identifiers: candidate.identifiers,
  cover_references: [],
  metadata_state: "confirmed",
};

beforeEach(() => {
  apiMock.mockReset();
  notifyMock.mockReset();
  apiMock.mockImplementation(async (path: string) => {
    if (path === "/tool-policies") return [];
    if (path.startsWith("/books/lookup?"))
      return { candidates: [candidate], issues: [] };
    if (path === "/books/editions") return edition;
    if (path === "/nodes/copy-one/book-binding") return {};
    if (path === "/books/editions/edition-new") return edition;
    throw new Error(`Unexpected request: ${path}`);
  });
});
afterEach(() => cleanup());

describe("Book metadata ownership", () => {
  it("seeds every editor field from a newly attached edition", async () => {
    render(BookPanel, { node, onchanged: vi.fn() });
    await fireEvent.click(screen.getByRole("button", { name: "Look up" }));
    await fireEvent.click(
      await screen.findByRole("button", { name: "Use edition" }),
    );
    await fireEvent.click(
      await screen.findByRole("button", {
        name: "Edit bibliographic metadata",
      }),
    );
    for (const [label, value] of [
      ["Title", "Collected essays"],
      ["Subtitle", "A selection"],
      ["Publisher", "Example Press"],
      ["Publication year / date", "2001"],
      ["Page count", "240"],
      ["Format", "Paperback"],
      ["Series", "Essays"],
      ["Description", "Collected writings."],
      [/Subjects/, "History, History"],
      [/Contributors/, "author | A. Author"],
      [/Identifiers/, "isbn_13 | 9781234567897"],
      [/Languages/, "en"],
    ] as const) {
      expect(screen.getByLabelText(label)).toHaveProperty("value", value);
    }
  });
  it("pins the node version before creation and serializes candidate attachment", async () => {
    let resolveCreate!: (value: typeof edition) => void;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/tool-policies") return [];
      if (path.startsWith("/books/lookup?"))
        return {
          candidates: [
            candidate,
            {
              ...candidate,
              title: "Another edition",
              evidence: { ...candidate.evidence, source_record_id: "OL456" },
            },
          ],
          issues: [],
        };
      if (path === "/books/editions")
        return new Promise((resolve) => {
          resolveCreate = resolve;
        });
      if (path === "/nodes/copy-one/book-binding") return {};
      throw new Error(path);
    });
    const changed = vi.fn();
    const view = render(BookPanel, { node, onchanged: changed });
    await fireEvent.click(screen.getByRole("button", { name: "Look up" }));
    const choices = await screen.findAllByRole("button", {
      name: "Use edition",
    });
    await fireEvent.click(choices[0]);
    expect(choices[1]).toHaveProperty("disabled", true);
    expect(screen.getByRole("button", { name: "Look up" })).toHaveProperty(
      "disabled",
      true,
    );
    await view.rerender({ node: { ...node, version: 9 }, onchanged: vi.fn() });
    resolveCreate(edition);
    await screen.findByRole("button", { name: "Edit bibliographic metadata" });
    expect(apiMock).toHaveBeenCalledWith("/nodes/copy-one/book-binding", {
      method: "POST",
      json: { edition_id: edition.id, expected_node_version: 4 },
    });
    expect(
      apiMock.mock.calls.filter(([path]) => path === "/books/editions"),
    ).toHaveLength(1);
    expect(changed).toHaveBeenCalledOnce();
  });

  it("reuses a persisted edition after a failed attachment", async () => {
    let attempts = 0;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/tool-policies") return [];
      if (path.startsWith("/books/lookup?"))
        return { candidates: [candidate], issues: [] };
      if (path === "/books/editions") return edition;
      if (path === "/nodes/copy-one/book-binding") {
        if (++attempts === 1) throw new ApiErrorMock("Copy changed", 409);
        return {};
      }
      throw new Error(path);
    });
    const view = render(BookPanel, { node, onchanged: vi.fn() });
    await fireEvent.click(screen.getByRole("button", { name: "Look up" }));
    await fireEvent.click(
      await screen.findByRole("button", { name: "Use edition" }),
    );
    const retry = await screen.findByRole("button", {
      name: "Retry attachment",
    });
    await waitFor(() => expect(retry).toHaveProperty("disabled", false));
    await view.rerender({ node: { ...node, version: 5 }, onchanged: vi.fn() });
    await fireEvent.click(retry);
    await screen.findByRole("button", { name: "Edit bibliographic metadata" });
    expect(
      apiMock.mock.calls.filter(([path]) => path === "/books/editions"),
    ).toHaveLength(1);
    expect(apiMock).toHaveBeenLastCalledWith("/nodes/copy-one/book-binding", {
      method: "POST",
      json: { edition_id: edition.id, expected_node_version: 5 },
    });
  });

  it("reconciles a lost creation response using its original ID", async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/tool-policies") return [];
      if (path.startsWith("/books/lookup?"))
        return { candidates: [candidate], issues: [] };
      if (path === "/books/editions") throw new Error("Response lost");
      if (path === "/books/editions/edition-new") return edition;
      if (path === "/nodes/copy-one/book-binding") return {};
      throw new Error(path);
    });
    render(BookPanel, { node, onchanged: vi.fn() });
    await fireEvent.click(screen.getByRole("button", { name: "Look up" }));
    await fireEvent.click(
      await screen.findByRole("button", { name: "Use edition" }),
    );
    const retry = await screen.findByRole("button", {
      name: "Retry attachment",
    });
    await waitFor(() => expect(retry).toHaveProperty("disabled", false));
    await fireEvent.click(retry);
    await screen.findByRole("button", { name: "Edit bibliographic metadata" });
    expect(
      apiMock.mock.calls.filter(([path]) => path === "/books/editions"),
    ).toHaveLength(1);
    expect(apiMock).toHaveBeenCalledWith("/books/editions/edition-new");
  });

  it("does not bind or notify after unmount during creation", async () => {
    let resolveCreate!: (value: typeof edition) => void;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/tool-policies") return [];
      if (path.startsWith("/books/lookup?"))
        return { candidates: [candidate], issues: [] };
      if (path === "/books/editions")
        return new Promise((resolve) => {
          resolveCreate = resolve;
        });
      throw new Error(path);
    });
    const changed = vi.fn();
    const view = render(BookPanel, { node, onchanged: changed });
    await fireEvent.click(screen.getByRole("button", { name: "Look up" }));
    await fireEvent.click(
      await screen.findByRole("button", { name: "Use edition" }),
    );
    view.unmount();
    resolveCreate(edition);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(
      apiMock.mock.calls.some(([path]) => path.includes("/book-binding")),
    ).toBe(false);
    expect(changed).not.toHaveBeenCalled();
    expect(notifyMock).not.toHaveBeenCalled();
  });

  it("serializes saves and reloads a stale edition into the editor", async () => {
    let rejectPatch!: (error: Error) => void;
    const fresh = { ...edition, version: 2, title: "New server title" };
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/tool-policies") return [];
        if (options?.method === "PATCH")
          return new Promise((_, reject) => {
            rejectPatch = reject;
          });
        if (path === "/books/editions/edition-new")
          return apiMock.mock.calls.some(([, opts]) => opts?.method === "PATCH")
            ? fresh
            : edition;
        throw new Error(path);
      },
    );
    render(BookPanel, {
      node: { ...node, book: { edition_id: edition.id } as NodeDetail["book"] },
      onchanged: vi.fn(),
    });
    await fireEvent.click(
      await screen.findByRole("button", {
        name: "Edit bibliographic metadata",
      }),
    );
    await fireEvent.input(screen.getByLabelText("Title"), {
      target: { value: "My edit" },
    });
    const save = screen.getByRole("button", { name: "Save edition" });
    await fireEvent.click(save);
    expect(save).toHaveProperty("disabled", true);
    expect(
      apiMock.mock.calls.filter(([, opts]) => opts?.method === "PATCH"),
    ).toHaveLength(1);
    expect(
      apiMock.mock.calls.find(([, opts]) => opts?.method === "PATCH")?.[1].json,
    ).toMatchObject({
      expected_version: 1,
      title: "My edit",
      subjects: ["History", "History"],
    });
    rejectPatch(new ApiErrorMock("Edition changed", 409));
    await waitFor(() =>
      expect(screen.getByLabelText("Title")).toHaveProperty(
        "value",
        "New server title",
      ),
    );
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Save edition" }),
      ).toHaveProperty("disabled", false),
    );
  });
  it("refreshes a conflicted copy before an explicit retry, without creating another edition", async () => {
    let attempts = 0;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/tool-policies") return [];
      if (path.startsWith("/books/lookup?"))
        return { candidates: [candidate], issues: [] };
      if (path === "/books/editions") return edition;
      if (path === "/nodes/copy-one")
        return { ...node, version: 7, provisional_name: "Reviewed copy" };
      if (path === "/nodes/copy-one/book-binding") {
        if (++attempts === 1) throw new ApiErrorMock("Copy changed", 409);
        return {};
      }
      throw new Error(path);
    });
    render(BookPanel, { node, onchanged: vi.fn() });
    await fireEvent.click(screen.getByRole("button", { name: "Look up" }));
    await fireEvent.click(
      await screen.findByRole("button", { name: "Use edition" }),
    );
    await fireEvent.click(
      await screen.findByRole("button", { name: "Refresh copy" }),
    );
    await screen.findByText(/Reviewed copy · version 7/);
    expect(attempts).toBe(1);
    await fireEvent.click(
      screen.getByRole("button", { name: "Retry attachment" }),
    );
    await screen.findByRole("button", { name: "Edit bibliographic metadata" });
    expect(apiMock).toHaveBeenLastCalledWith("/nodes/copy-one/book-binding", {
      method: "POST",
      json: { edition_id: edition.id, expected_node_version: 7 },
    });
    expect(
      apiMock.mock.calls.filter(([path]) => path === "/books/editions"),
    ).toHaveLength(1);
  });

  it("recognizes an already committed binding after its response was lost", async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/tool-policies") return [];
      if (path.startsWith("/books/lookup?"))
        return { candidates: [candidate], issues: [] };
      if (path === "/books/editions") return edition;
      if (path === "/nodes/copy-one/book-binding")
        throw new Error("Response lost");
      if (path === "/nodes/copy-one")
        return { ...node, version: 5, book: { edition_id: edition.id } };
      throw new Error(path);
    });
    const changed = vi.fn();
    render(BookPanel, { node, onchanged: changed });
    await fireEvent.click(screen.getByRole("button", { name: "Look up" }));
    await fireEvent.click(
      await screen.findByRole("button", { name: "Use edition" }),
    );
    await fireEvent.click(
      await screen.findByRole("button", { name: "Refresh copy" }),
    );
    await screen.findByRole("button", { name: "Edit bibliographic metadata" });
    expect(changed).toHaveBeenCalledOnce();
    expect(
      apiMock.mock.calls.filter(
        ([path]) => path === "/nodes/copy-one/book-binding",
      ),
    ).toHaveLength(1);
  });
  it("releases a definitely rejected creation so another candidate can be chosen", async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/tool-policies") return [];
      if (path.startsWith("/books/lookup?"))
        return { candidates: [candidate], issues: [] };
      if (path === "/books/editions")
        throw new ApiErrorMock("Invalid metadata", 422);
      throw new Error(path);
    });
    render(BookPanel, { node, onchanged: vi.fn() });
    await fireEvent.click(screen.getByRole("button", { name: "Look up" }));
    await fireEvent.click(
      await screen.findByRole("button", { name: "Use edition" }),
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Look up" })).toHaveProperty(
        "disabled",
        false,
      ),
    );
    expect(
      screen.queryByRole("button", { name: "Retry attachment" }),
    ).toBeNull();
    expect(notifyMock).toHaveBeenCalledWith("Invalid metadata", "danger");
  });
});
