// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { tick } from "svelte";
import type { AttributeDefinition, CatalogueResponse } from "$lib/api/types";

import CataloguePage from "./+page.svelte";

const { apiMock, gotoMock, notifyMock, pageStore, ApiErrorMock } = vi.hoisted(
  () => {
    let value = { url: new URL("http://localhost/catalogue") };
    const subscribers = new Set<(next: typeof value) => void>();
    class ApiErrorMock extends Error {
      constructor(
        message: string,
        readonly status: number,
        readonly detail: unknown,
      ) {
        super(message);
      }
    }
    return {
      apiMock: vi.fn(),
      gotoMock: vi.fn(),
      notifyMock: vi.fn(),
      ApiErrorMock,
      pageStore: {
        subscribe(subscriber: (next: typeof value) => void) {
          subscribers.add(subscriber);
          subscriber(value);
          return () => subscribers.delete(subscriber);
        },
        set(next: typeof value) {
          value = next;
          subscribers.forEach((subscriber) => subscriber(value));
        },
      },
    };
  },
);

vi.mock("$lib/api/client", () => ({
  api: apiMock,
  ApiError: ApiErrorMock,
  mediaUrl: (mediaId: string) => `/media/${mediaId}`,
}));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$app/stores", () => ({ page: pageStore }));
vi.mock("$app/navigation", () => ({ goto: gotoMock }));

const filterDefinitions: AttributeDefinition[] = [
  ["colour", "Colour", "text"],
  ["quantity", "Quantity", "number"],
  ["signed", "Signed", "boolean"],
  ["acquired", "Acquired", "date"],
].map(([key, display_name, value_type]) => ({
  id: key,
  key,
  display_name,
  value_type: value_type as AttributeDefinition["value_type"],
  revision: 1,
  value_schema: {},
  facetable: true,
  searchable: true,
  display_priority: 0,
  search_weight: 1,
  applicable_kind_keys: ["item"],
  is_system: false,
  retired_at: null,
  mutation_pin_supported: true,
}));

beforeEach(() => {
  pageStore.set({ url: new URL("http://localhost/catalogue") });
  history.replaceState(null, "", "/catalogue");
  localStorage.clear();
  apiMock.mockReset();
  notifyMock.mockReset();
  apiMock.mockImplementation(async (path: string) => {
    if (path === "/metadata/attribute-definitions") return filterDefinitions;
    if (path === "/nodes/kinds") return [];
    if (path === "/catalogue/views") return { views: [], limit: 50 };
    if (path === "/locations/tree") return { nodes: [] };
    if (path === "/collections") {
      return [
        {
          id: "collection-tools",
          display_name: "Field kit",
          normalized_name: "field kit",
          revision: 1,
          archived_at: null,
          created_at: "2026-08-21T10:00:00Z",
          updated_at: "2026-08-21T10:00:00Z",
          member_count: 2,
        },
      ];
    }
    if (path.startsWith("/catalogue?")) {
      return {
        results: [],
        has_more: false,
        applied_mode: "lexical",
        semantic_state: "not_requested",
        semantic_detail: null,
      };
    }
    throw new Error(`Unexpected API request: ${path}`);
  });
});

afterEach(() => cleanup());

describe("catalogue search mode explanations", () => {
  it("gives every retained mode an accessible, accurate explanation", async () => {
    render(CataloguePage);

    const explanations = [
      [
        "Words",
        "search-mode-words-description",
        "Finds your words in names, notes and label text, even with a small typo in a name.",
      ],
      [
        "Smart",
        "search-mode-smart-description",
        "Finds your words, and also things described in other words where the server is set up for it.",
      ],
      [
        "Meaning",
        "search-mode-meaning-description",
        "Finds things by what they are, whatever words describe them. The server has to be set up for it.",
      ],
    ] as const;

    for (const [label, descriptionId, description] of explanations) {
      const button = screen.getByRole("button", { name: label });
      expect(button.getAttribute("aria-describedby")).toBe(descriptionId);
      expect(screen.getByRole("tooltip", { name: description })).toBeTruthy();
    }

    const smart = screen.getByRole("button", { name: "Smart" });
    smart.focus();
    expect(document.activeElement).toBe(smart);
  });

  it("keeps the retained search controls aligned with their API mode values", async () => {
    render(CataloguePage);

    for (const [label, mode] of [
      ["Smart", "hybrid"],
      ["Meaning", "semantic"],
      ["Words", "lexical"],
    ] as const) {
      await fireEvent.click(screen.getByRole("button", { name: label }));
      await waitFor(() =>
        expect(
          apiMock.mock.calls.some(([path]) =>
            String(path).includes(`search_mode=${mode}`),
          ),
        ).toBe(true),
      );
    }
  });

  it("defaults to Things and persists an explicit structural search scope", async () => {
    render(CataloguePage);

    await waitFor(() =>
      expect(
        apiMock.mock.calls.some(([path]) =>
          String(path).includes("scope=items"),
        ),
      ).toBe(true),
    );

    await fireEvent.click(screen.getByRole("button", { name: "Everything" }));
    await waitFor(() =>
      expect(
        apiMock.mock.calls.some(([path]) =>
          String(path).includes("scope=everything"),
        ),
      ).toBe(true),
    );
    expect(new URL(window.location.href).searchParams.get("scope")).toBe(
      "everything",
    );
  });

  it("preserves a special URL scope and identifies it honestly", async () => {
    pageStore.set({
      url: new URL("http://localhost/catalogue?scope=photos"),
    });
    render(CataloguePage);

    expect(screen.getByRole("status").textContent).toContain(
      "Photo records only",
    );
    await waitFor(() =>
      expect(
        apiMock.mock.calls.some(([path]) =>
          String(path).includes("scope=photos"),
        ),
      ).toBe(true),
    );
    expect(new URL(window.location.href).searchParams.get("scope")).toBe(
      "photos",
    );
  });

  it("offers the current search in Focus", async () => {
    pageStore.set({
      url: new URL("http://localhost/catalogue?q=lamp&kind=item"),
    });
    render(CataloguePage);

    const link = await screen.findByRole("link", {
      name: "Browse in Focus",
    });
    const url = new URL(link.getAttribute("href")!, "http://localhost");
    expect(url.pathname).toBe("/review");
    expect(url.searchParams.get("focus")).toBe("1");
    expect(url.searchParams.get("focus_source")).toBe("find");
    const find = new URLSearchParams(url.searchParams.get("find")!);
    expect(find.get("q")).toBe("lamp");
    expect(find.get("kind")).toBe("item");
    expect(find.has("offset")).toBe(false);
    expect(find.has("limit")).toBe(false);
  });

  it("hydrates and serializes a collection filter in the URL and catalogue request", async () => {
    pageStore.set({
      url: new URL("http://localhost/catalogue?collection_id=collection-tools"),
    });
    render(CataloguePage);

    await waitFor(() =>
      expect(
        apiMock.mock.calls.some(([path]) =>
          String(path).includes("collection_id=collection-tools"),
        ),
      ).toBe(true),
    );
    await fireEvent.click(screen.getByRole("button", { name: /Filters/ }));
    expect(
      screen.getByRole("combobox", { name: "Filter by collection" }),
    ).toHaveProperty("value", "collection-tools");
    expect(
      new URL(window.location.href).searchParams.get("collection_id"),
    ).toBe("collection-tools");
  });

  it("passes the active collection through image search", async () => {
    pageStore.set({
      url: new URL("http://localhost/catalogue?collection_id=collection-tools"),
    });
    let imageRequest: Record<string, unknown> | undefined;
    apiMock.mockImplementation(
      async (path: string, options?: { json?: Record<string, unknown> }) => {
        if (path === "/nodes/kinds") return [];
        if (path === "/locations/tree") return { nodes: [] };
        if (path === "/collections")
          return [
            {
              id: "collection-tools",
              display_name: "Field kit",
              normalized_name: "field kit",
              revision: 1,
              archived_at: null,
              created_at: "2026-08-21T10:00:00Z",
              updated_at: "2026-08-21T10:00:00Z",
              member_count: 2,
            },
          ];
        if (path.startsWith("/catalogue?"))
          return {
            results: [],
            has_more: false,
            applied_mode: "lexical",
            semantic_state: "not_requested",
            semantic_detail: null,
          };
        if (path === "/catalogue/image-search") {
          imageRequest = options?.json;
          return {
            results: [],
            has_more: false,
            applied_mode: "image",
            semantic_state: "ready",
            semantic_detail: null,
          };
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    const { container } = render(CataloguePage);
    const file = new File(["pixels"], "sample.jpg", { type: "image/jpeg" });
    const input =
      container.querySelector<HTMLInputElement>('input[type="file"]');
    expect(input).toBeTruthy();
    await fireEvent.change(input as HTMLInputElement, {
      target: { files: [file] },
    });
    await waitFor(() =>
      expect(imageRequest?.collection_id).toBe("collection-tools"),
    );
  });

  it("clears a deep-linked collection when the server lacks the endpoint and omits it from search requests", async () => {
    pageStore.set({
      url: new URL("http://localhost/catalogue?collection_id=collection-tools"),
    });
    const searchRequests: string[] = [];
    let imageRequest: Record<string, unknown> | undefined;
    apiMock.mockImplementation(
      async (path: string, options?: { json?: Record<string, unknown> }) => {
        if (path === "/nodes/kinds") return [];
        if (path === "/locations/tree") return { nodes: [] };
        if (path === "/collections")
          throw new ApiErrorMock("Not found", 404, {});
        if (path.startsWith("/catalogue?")) {
          searchRequests.push(path);
          return {
            results: [],
            has_more: false,
            applied_mode: "lexical",
            semantic_state: "not_requested",
            semantic_detail: null,
          };
        }
        if (path === "/catalogue/image-search") {
          imageRequest = options?.json;
          return {
            results: [],
            has_more: false,
            applied_mode: "image",
            semantic_state: "ready",
            semantic_detail: null,
          };
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );

    const { container } = render(CataloguePage);
    expect((await screen.findByRole("status")).textContent).toMatch(
      /server upgrade required/i,
    );
    await waitFor(() => expect(searchRequests.length).toBeGreaterThan(0));
    expect(
      searchRequests.every((path) => !path.includes("collection_id=")),
    ).toBe(true);
    expect(
      new URL(window.location.href).searchParams.has("collection_id"),
    ).toBe(false);

    const file = new File(["pixels"], "sample.jpg", { type: "image/jpeg" });
    const input =
      container.querySelector<HTMLInputElement>('input[type="file"]');
    await fireEvent.change(input as HTMLInputElement, {
      target: { files: [file] },
    });
    await waitFor(() => expect(imageRequest).toBeDefined());
    expect(imageRequest && "collection_id" in imageRequest).toBe(false);
  });
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

const emptyResponse: CatalogueResponse = {
  query: null,
  requested_mode: "lexical",
  applied_mode: "lexical",
  semantic_state: "not_requested",
  semantic_model_revision_id: null,
  semantic_detail: null,
  results: [],
  limit: 100,
  offset: 0,
  has_more: false,
};

const oneRecord = {
  ...emptyResponse,
  has_more: true,
  results: [
    {
      id: "first",
      parent_id: null,
      kind: {
        id: "kind-thing",
        key: "thing",
        display_name: "Thing",
        icon: null,
        suggests_children: false,
        label_by_default: false,
        usually_portable: true,
        is_structural: false,
      },
      title: "First record",
      description: null,
      record_state: "ready",
      version: 1,
      breadcrumb: [],
      representative_media_id: null,
      matched_media_id: null,
      taxonomy_paths: [],
      attributes: {},
      tags: [],
      bibliographic: {},
      score: 1,
      match_reasons: [],
      created_at: "2026-10-01",
      updated_at: "2026-10-01",
    },
  ],
} as CatalogueResponse;

describe("catalogue request ownership", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("removes an available collection filter from both the request and URL when cleared", async () => {
    pageStore.set({
      url: new URL("http://localhost/catalogue?collection_id=collection-tools"),
    });
    render(CataloguePage);
    await vi.advanceTimersByTimeAsync(300);
    expect(
      new URL(window.location.href).searchParams.get("collection_id"),
    ).toBe("collection-tools");
    await fireEvent.click(screen.getByRole("button", { name: /Filters/ }));
    await fireEvent.change(
      screen.getByRole("combobox", { name: "Filter by collection" }),
      { target: { value: "" } },
    );
    await vi.advanceTimersByTimeAsync(300);
    const searches = apiMock.mock.calls.filter(([path]) =>
      String(path).startsWith("/catalogue?"),
    );
    expect(String(searches.at(-1)?.[0])).not.toContain("collection_id=");
    expect(
      new URL(window.location.href).searchParams.has("collection_id"),
    ).toBe(false);
  });

  it("invalidates an older response as soon as the query changes, before the debounce fires", async () => {
    const old = deferred<CatalogueResponse>();
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string) =>
      path.startsWith("/catalogue?") && path.includes("q=old")
        ? old.promise
        : base(path),
    );
    pageStore.set({ url: new URL("http://localhost/catalogue?q=old") });
    render(CataloguePage);
    await vi.advanceTimersByTimeAsync(300);
    expect(
      apiMock.mock.calls.some(([path]) => String(path).includes("q=old")),
    ).toBe(true);
    await fireEvent.input(
      screen.getByRole("textbox", { name: "Search catalogue" }),
      { target: { value: "new" } },
    );
    old.resolve(emptyResponse);
    await tick();
    await vi.advanceTimersByTimeAsync(0);
    expect(new URL(window.location.href).searchParams.has("q")).toBe(false);
    await vi.advanceTimersByTimeAsync(300);
    expect(new URL(window.location.href).searchParams.get("q")).toBe("new");
  });

  it("does not append a new query into old results while its fresh search is debouncing", async () => {
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string) =>
      path.startsWith("/catalogue?") ? oneRecord : base(path),
    );
    render(CataloguePage);
    await vi.advanceTimersByTimeAsync(300);
    const more = screen.getByRole("button", { name: "Load more" });
    expect(more).toHaveProperty("disabled", false);
    await fireEvent.input(
      screen.getByRole("textbox", { name: "Search catalogue" }),
      { target: { value: "new" } },
    );
    expect(more).toHaveProperty("disabled", true);
    await fireEvent.click(more);
    await vi.advanceTimersByTimeAsync(300);
    const latest = String(
      apiMock.mock.calls
        .filter(([path]) => String(path).startsWith("/catalogue?"))
        .at(-1)?.[0],
    );
    expect(latest).toContain("q=new");
    expect(latest).toContain("offset=0");
  });

  it("offers no CSV for results that no longer match the search", async () => {
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string) => {
      if (path.includes("q=bad")) throw new Error("Search failed");
      return path.startsWith("/catalogue?") ? oneRecord : base(path);
    });
    render(CataloguePage);
    await vi.advanceTimersByTimeAsync(300);
    expect(screen.getByRole("button", { name: "Export CSV" })).toBeTruthy();
    await fireEvent.input(
      screen.getByRole("textbox", { name: "Search catalogue" }),
      { target: { value: "bad" } },
    );
    await vi.advanceTimersByTimeAsync(300);
    expect(screen.getByText("First record")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Export CSV" })).toBeNull();
  });

  it("makes pending search failures inert after unmount", async () => {
    const pending = deferred<CatalogueResponse>();
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string) =>
      path.startsWith("/catalogue?") ? pending.promise : base(path),
    );
    const { unmount } = render(CataloguePage);
    await vi.advanceTimersByTimeAsync(300);
    unmount();
    pending.reject(new Error("Obsolete search failure"));
    await vi.advanceTimersByTimeAsync(0);
    expect(notifyMock).not.toHaveBeenCalled();
  });

  it("cancels the text debounce for a photo and releases the photo control when text supersedes it", async () => {
    const photo = deferred<CatalogueResponse>();
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string) =>
      path === "/catalogue/image-search" ? photo.promise : base(path),
    );
    const { container } = render(CataloguePage);
    await vi.advanceTimersByTimeAsync(0);
    const reader = vi
      .spyOn(FileReader.prototype, "readAsDataURL")
      .mockImplementation(function (this: FileReader) {
        Object.defineProperty(this, "result", {
          value: "data:image/jpeg;base64,cGl4ZWxz",
          configurable: true,
        });
        this.dispatchEvent(new ProgressEvent("load"));
      });
    try {
      const input =
        container.querySelector<HTMLInputElement>('input[type="file"]')!;
      await fireEvent.change(input, {
        target: {
          files: [new File(["pixels"], "sample.jpg", { type: "image/jpeg" })],
        },
      });
      await vi.advanceTimersByTimeAsync(300);
      expect(
        apiMock.mock.calls.some(([path]) =>
          String(path).startsWith("/catalogue?"),
        ),
      ).toBe(false);
      await fireEvent.input(
        screen.getByRole("textbox", { name: "Search catalogue" }),
        { target: { value: "new" } },
      );
      await vi.advanceTimersByTimeAsync(300);
      expect(screen.getByRole("button", { name: "Photo" })).toHaveProperty(
        "disabled",
        false,
      );
      photo.resolve({
        ...emptyResponse,
        applied_mode: "image",
        semantic_state: "ready",
      });
      await vi.advanceTimersByTimeAsync(0);
      expect(screen.queryByText("sample.jpg")).toBeNull();
      expect(new URL(window.location.href).searchParams.get("q")).toBe("new");
    } finally {
      reader.mockRestore();
    }
  });
});

describe("records without a confirmed category", () => {
  const lastSearch = () =>
    new URLSearchParams(
      String(
        apiMock.mock.calls.findLast(([path]) =>
          String(path).startsWith("/catalogue?"),
        )?.[0],
      ).split("?")[1],
    );

  it("filters for them from the category control and replaces a chosen category", async () => {
    const category = {
      id: "category-tools",
      display_name: "Tools",
      full_path: ["Tools"],
    };
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string) =>
      path === "/metadata/categories?include_legacy=false"
        ? [category]
        : base(path),
    );
    pageStore.set({
      url: new URL("http://localhost/catalogue?category_id=category-tools"),
    });
    render(CataloguePage);
    await waitFor(() =>
      expect(lastSearch().get("category_id")).toBe("category-tools"),
    );
    await fireEvent.click(screen.getByRole("button", { name: /Filters/ }));
    const control = screen.getByRole<HTMLSelectElement>("combobox", {
      name: "Filter by category",
    });
    await waitFor(() => expect(control.value).toBe("category-tools"));

    await fireEvent.change(control, { target: { value: "suggested" } });
    await waitFor(() =>
      expect(lastSearch().get("category_state")).toBe("suggested"),
    );
    expect(lastSearch().has("category_id")).toBe(false);
    expect(window.location.search).toContain("category_state=suggested");
    expect(window.location.search).not.toContain("category_id");

    await fireEvent.change(control, { target: { value: "category-tools" } });
    await waitFor(() =>
      expect(lastSearch().get("category_id")).toBe("category-tools"),
    );
    expect(lastSearch().has("category_state")).toBe(false);
  });

  it("restores the filter from a link and clears it with the others", async () => {
    pageStore.set({
      url: new URL("http://localhost/catalogue?category_state=none"),
    });
    render(CataloguePage);
    await waitFor(() =>
      expect(lastSearch().get("category_state")).toBe("none"),
    );
    await fireEvent.click(screen.getByRole("button", { name: /Filters/ }));
    expect(
      screen.getByRole<HTMLSelectElement>("combobox", {
        name: "Filter by category",
      }).value,
    ).toBe("none");
    // The panel's own button; the empty result offers a second one.
    await fireEvent.click(
      screen.getAllByRole("button", { name: "Clear filters" })[0]!,
    );
    await waitFor(() => expect(lastSearch().has("category_state")).toBe(false));
  });
});

describe("configured catalogue filters", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("hydrates a numeric range and tag, preserves every filter in the URL, and clears them together", async () => {
    const params = new URLSearchParams({
      property_filters: JSON.stringify([
        { key: "quantity", operator: "gte", value: 0 },
        { key: "quantity", operator: "lte", value: 10 },
      ]),
      tag: "Grandpa",
      location_id: "drawer",
      kind: "item",
      state: "archived",
      loose_only: "true",
    });
    pageStore.set({ url: new URL(`http://localhost/catalogue?${params}`) });
    render(CataloguePage);
    await vi.advanceTimersByTimeAsync(300);
    const searches = () =>
      apiMock.mock.calls.filter(([path]) =>
        String(path).startsWith("/catalogue?"),
      );
    const latest = new URL(String(searches().at(-1)?.[0]), "http://localhost");
    expect(JSON.parse(latest.searchParams.get("property_filters")!)).toEqual([
      { key: "quantity", operator: "gte", value: 0 },
      { key: "quantity", operator: "lte", value: 10 },
    ]);
    expect(latest.searchParams.get("tag")).toBe("Grandpa");
    expect(latest.searchParams.get("include_archived")).toBe("true");
    expect(new URL(location.href).searchParams.get("location_id")).toBe(
      "drawer",
    );
    await fireEvent.click(screen.getByRole("button", { name: /Filters/ }));
    expect(
      screen
        .getAllByRole("spinbutton", { name: "Value for Quantity" })
        .map((input) => (input as HTMLInputElement).value),
    ).toEqual(["0", "10"]);
    expect(
      screen.getByRole("checkbox", { name: "Include archived" }),
    ).toHaveProperty("disabled", true);
    await fireEvent.click(
      screen.getAllByRole("button", { name: "Clear filters" })[0],
    );
    await vi.advanceTimersByTimeAsync(300);
    const cleared = new URL(String(searches().at(-1)?.[0]), "http://localhost");
    for (const key of [
      "property_filters",
      "tag",
      "location_id",
      "kind",
      "state",
      "loose_only",
      "include_archived",
    ])
      expect(cleared.searchParams.has(key)).toBe(false);
  });

  it("requests observed colour values without applying colour to its own suggestions", async () => {
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string) =>
      path.startsWith("/catalogue/filter-values?")
        ? {
            field: "property",
            key: "colour",
            suggestions: [{ value: "dark red", count: 3 }],
            has_more: false,
          }
        : base(path),
    );
    render(CataloguePage);
    await vi.advanceTimersByTimeAsync(300);
    await fireEvent.click(screen.getByRole("button", { name: /Filters/ }));
    await fireEvent.change(
      screen.getByRole("combobox", { name: "Add property filter" }),
      { target: { value: "colour" } },
    );
    const input = screen.getByRole("combobox", { name: "Value for Colour" });
    await fireEvent.focus(input);
    await fireEvent.input(input, { target: { value: "red" } });
    await vi.advanceTimersByTimeAsync(300);
    const suggestion = String(
      apiMock.mock.calls
        .filter(([path]) =>
          String(path).startsWith("/catalogue/filter-values?"),
        )
        .at(-1)?.[0],
    );
    const params = new URL(suggestion, "http://localhost").searchParams;
    expect(params.get("q")).toBe("red");
    expect(params.get("key")).toBe("colour");
    expect(params.has("property_filters")).toBe(false);
    expect(document.querySelector('option[value="dark red"]')).toBeTruthy();
    expect(
      JSON.parse(new URL(location.href).searchParams.get("property_filters")!),
    ).toEqual([{ key: "colour", operator: "contains", value: "red" }]);
  });

  it("reapplies filters to the retained photo query and drops late image results", async () => {
    const base = apiMock.getMockImplementation()!;
    const older = deferred<CatalogueResponse>();
    let imageCalls = 0;
    apiMock.mockImplementation((path: string) =>
      path === "/catalogue/image-search"
        ? ++imageCalls === 1
          ? older.promise
          : { ...emptyResponse, applied_mode: "image", semantic_state: "ready" }
        : base(path),
    );
    const { container } = render(CataloguePage);
    await vi.advanceTimersByTimeAsync(0);
    const reader = vi
      .spyOn(FileReader.prototype, "readAsDataURL")
      .mockImplementation(function (this: FileReader) {
        Object.defineProperty(this, "result", {
          value: "data:image/jpeg;base64,cGl4ZWxz",
          configurable: true,
        });
        this.dispatchEvent(new ProgressEvent("load"));
      });
    try {
      await fireEvent.change(container.querySelector('input[type="file"]')!, {
        target: {
          files: [new File(["pixels"], "stamp.jpg", { type: "image/jpeg" })],
        },
      });
      await vi.advanceTimersByTimeAsync(300);
      await fireEvent.click(screen.getByRole("button", { name: /Filters/ }));
      await fireEvent.change(
        screen.getByRole("combobox", { name: "Add property filter" }),
        { target: { value: "signed" } },
      );
      await fireEvent.change(
        screen.getByRole("combobox", { name: "Value for Signed" }),
        { target: { value: "false" } },
      );
      await vi.advanceTimersByTimeAsync(300);
      const request = apiMock.mock.calls
        .filter(([path]) => path === "/catalogue/image-search")
        .at(-1)?.[1]?.json;
      expect(request.property_filters).toEqual([
        { key: "signed", operator: "eq", value: false },
      ]);
      expect(request.base64_data).toBe("cGl4ZWxz");
      older.resolve({
        ...emptyResponse,
        semantic_detail: "Obsolete photo result",
        applied_mode: "image",
      });
      await vi.advanceTimersByTimeAsync(0);
      expect(screen.queryByText(/Obsolete photo result/)).toBeNull();
      expect(screen.getByText("stamp.jpg")).toBeTruthy();
    } finally {
      reader.mockRestore();
    }
  });

  it("keeps malformed saved filters visible and blocks a broader search until cleared", async () => {
    pageStore.set({
      url: new URL("http://localhost/catalogue?property_filters=broken"),
    });
    render(CataloguePage);
    await vi.advanceTimersByTimeAsync(300);
    expect(screen.getByRole("alert").textContent).toContain(
      "invalid property filters",
    );
    expect(
      apiMock.mock.calls.some(([path]) =>
        String(path).startsWith("/catalogue?"),
      ),
    ).toBe(false);
    await fireEvent.click(
      screen.getByRole("button", { name: "Clear filters" }),
    );
    await vi.advanceTimersByTimeAsync(300);
    expect(
      apiMock.mock.calls.some(([path]) =>
        String(path).startsWith("/catalogue?"),
      ),
    ).toBe(true);
  });
});

function record(id: string, title: string) {
  return {
    id,
    parent_id: null,
    kind: {
      id: "kind-thing",
      key: "thing",
      display_name: "Thing",
      icon: null,
      suggests_children: false,
      label_by_default: false,
      usually_portable: true,
      is_structural: false,
    },
    title,
    description: null,
    record_state: "ready",
    version: 1,
    breadcrumb: [],
    representative_media_id: null,
    matched_media_id: null,
    taxonomy_paths: [],
    attributes: {},
    tags: [],
    bibliographic: {},
    score: 1,
    match_reasons: [],
    created_at: "2026-10-01",
    updated_at: "2026-10-01",
  };
}

// Drawing long lists takes a while on a busy machine.
describe("changing many records at once", { timeout: 30_000 }, () => {
  const page = (rows: unknown[], hasMore: boolean) => ({
    results: rows,
    has_more: hasMore,
    applied_mode: "lexical",
    semantic_state: "not_requested",
    semantic_detail: null,
  });
  const searches = () =>
    apiMock.mock.calls
      .map(([path]) => String(path))
      .filter((path) => path.startsWith("/catalogue?"));

  function serve(total: number, commands?: (json: never) => unknown): void {
    const all = Array.from({ length: total }, (_, index) =>
      record(`row-${index}`, `Row ${index}`),
    );
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(
      async (path: string, options?: { json?: never }) => {
        if (path.startsWith("/catalogue?")) {
          const params = new URLSearchParams(path.split("?")[1]);
          const offset = Number(params.get("offset"));
          const limit = Number(params.get("limit"));
          return page(
            all.slice(offset, offset + limit),
            offset + limit < total,
          );
        }
        if (path === "/catalogue/commands") return commands?.(options!.json!);
        return base(path, options);
      },
    );
  }

  // With this many rows, text queries are far cheaper than role queries.
  it("selects everything a search matches, not only the loaded rows", async () => {
    serve(120);
    render(CataloguePage);
    await screen.findByText("Row 0");
    await fireEvent.click(screen.getByText("Select", { exact: true }));
    await fireEvent.click(screen.getByText("Select all matches"));
    await screen.findByText("120 selected");
    expect(searches().at(-1)).toContain("limit=200&offset=0");
    expect(notifyMock).not.toHaveBeenCalled();
  });

  it("stops at what one change can reach and says so", async () => {
    serve(230);
    render(CataloguePage);
    await screen.findByText("Row 0");
    await fireEvent.click(screen.getByText("Select", { exact: true }));
    await fireEvent.click(screen.getByText("Select all matches"));
    await screen.findByText("200 selected");
    expect(notifyMock).toHaveBeenCalledWith(
      expect.stringContaining("Selected the first 200 records"),
    );
  });

  it("selects only loaded rows of a search by meaning, which has no end", async () => {
    pageStore.set({
      url: new URL("http://localhost/catalogue?q=lamp&search_mode=semantic"),
    });
    serve(120);
    render(CataloguePage);
    await screen.findByRole("link", { name: /Row 0/ });
    await fireEvent.click(screen.getByRole("button", { name: "Select" }));
    await fireEvent.click(
      screen.getByRole("button", { name: "Select all 48 loaded" }),
    );
    await screen.findByText("48 selected");
    expect(searches().every((path) => path.includes("limit=48"))).toBe(true);
  });

  it("leaves out records whose title only looks similar to the words", async () => {
    pageStore.set({ url: new URL("http://localhost/catalogue?q=lamp") });
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string, options?: unknown) =>
      path.startsWith("/catalogue?")
        ? page(
            [
              {
                ...record("a", "Lamp"),
                match_reasons: ["fuzzy_title", "title"],
              },
              { ...record("b", "Ladder"), match_reasons: ["fuzzy_title"] },
              { ...record("c", "Desk light"), match_reasons: ["full_text"] },
            ],
            false,
          )
        : base(path, options),
    );
    render(CataloguePage);
    await screen.findByRole("link", { name: /Ladder/ });
    await fireEvent.click(screen.getByRole("button", { name: "Select" }));
    await fireEvent.click(
      screen.getByRole("button", { name: "Select all 2 matches" }),
    );
    await screen.findByText("2 selected");
    expect(notifyMock).toHaveBeenCalledWith(
      expect.stringContaining("One record was left out"),
    );
    expect(screen.queryByRole("button", { name: /^Select all/ })).toBeNull();
  });

  it("loads more even when a page repeats only rows that are already here", async () => {
    serve(120);
    render(CataloguePage);
    await screen.findByText("Row 47");
    // 48 records came in on top, so the next page holds what is on screen.
    const steady = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string, options?: unknown) =>
      steady(
        path.replace(/offset=(\d+)/, (_, at) => `offset=${Number(at) - 48}`),
        options,
      ),
    );
    await fireEvent.click(screen.getByText("Load more"));
    await screen.findByText("Row 48");
    expect(searches().slice(-2)).toEqual([
      expect.stringContaining("offset=48"),
      expect.stringContaining("offset=96"),
    ]);
    expect(screen.getAllByText("Row 47")).toHaveLength(1);
  });

  it("says when a longer list was only checked in part, or has no match", async () => {
    pageStore.set({ url: new URL("http://localhost/catalogue?q=lamp") });
    let titles = ["Lamp", "Ladder"];
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string, options?: unknown) =>
      path.startsWith("/catalogue?")
        ? page(
            titles.map((title) => ({
              ...record(title, title),
              match_reasons: ["fuzzy_title"],
            })),
            true,
          )
        : base(path, options),
    );
    render(CataloguePage);
    await screen.findByRole("link", { name: /Ladder/ });
    await fireEvent.click(screen.getByRole("button", { name: "Select" }));
    await fireEvent.click(
      screen.getByRole("button", { name: "Select all matches" }),
    );
    await screen.findByText("1 selected");
    expect(notifyMock.mock.lastCall![0]).toBe(
      "Selected 1 among the first 2 results. There may be more further down. One record was left out, because only its title looks similar to your words.",
    );

    titles = ["Ladder"];
    await fireEvent.click(screen.getByRole("button", { name: "Everything" }));
    await screen.findByText(/These titles only look similar/);
    expect(screen.queryByRole("button", { name: /^Select/ })).toBeNull();
  });

  it("keeps the selection when a property is loaded again for the form", async () => {
    pageStore.set({
      url: new URL(
        `http://localhost/catalogue?property_filters=${encodeURIComponent(
          JSON.stringify([{ key: "width", operator: "eq", value: 30 }]),
        )}`,
      ),
    });
    const width = {
      id: "width",
      key: "width",
      revision: 1,
      display_name: "Width",
      value_type: "number",
      value_schema: {},
      display_priority: 0,
      facetable: true,
      applicable_kind_keys: ["thing"],
      retired_at: null,
    };
    let revision = 1;
    serve(60, () => {
      revision = 2;
      throw new ApiErrorMock(
        "Command 0 (set_property) failed: Property width revision 2 differs from the expected 1",
        409,
        null,
      );
    });
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string, options?: unknown) =>
      path.startsWith("/metadata/attribute-definitions")
        ? [{ ...width, revision }]
        : base(path, options),
    );
    render(CataloguePage);
    await screen.findByText("Row 0");
    await fireEvent.click(screen.getByText("Select", { exact: true }));
    await fireEvent.click(screen.getByText("Select all matches"));
    await screen.findByText("60 selected");
    await fireEvent.click(screen.getByText("Edit…"));
    const dialog = within(await screen.findByRole("dialog"));
    await fireEvent.click(dialog.getByText("Property"));
    await fireEvent.change(dialog.getByRole("combobox", { name: "Property" }), {
      target: { value: "width" },
    });
    await fireEvent.input(dialog.getByLabelText("Width"), {
      target: { value: "30" },
    });
    const before = searches().length;
    await fireEvent.click(dialog.getByText("Preview"));
    await dialog.findByText(/Check the value and its unit/);
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(searches()).toHaveLength(before);
    expect(screen.getByText("60 selected")).toBeTruthy();
  });

  it("reads a list of more than 200 again after a change, all of it", async () => {
    let removed = false;
    const commands = (json: never) => {
      removed = true;
      const batch = json as { commands: { node: string }[] };
      return {
        results: batch.commands.map(() => ({ changed: true })),
        nodes: batch.commands.map(({ node }) => ({ id: node, version: 2 })),
      };
    };
    serve(230, commands);
    // The order shifts by one between two pages, so the second repeats a row.
    const steady = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string, options?: unknown) =>
      steady(path.replace("offset=200", "offset=199"), options),
    );
    const { component } = render(CataloguePage);
    await screen.findByText("Row 0");
    component.snapshot.restore({
      ...component.snapshot.capture()!,
      results: Array.from({ length: 210 }, (_, index) =>
        record(`row-${index}`, `Old row ${index}`),
      ) as never,
    });
    await screen.findByText("Old row 0");
    await fireEvent.click(screen.getByText("Select", { exact: true }));
    await fireEvent.click(screen.getByLabelText("Select Old row 0"));
    await fireEvent.click(screen.getByText("Edit…"));
    const dialog = within(await screen.findByRole("dialog"));
    await fireEvent.click(dialog.getByText("Tag"));
    await fireEvent.input(dialog.getByRole("combobox", { name: "Tag" }), {
      target: { value: "kitchen" },
    });
    await fireEvent.click(dialog.getByText("Preview"));
    const before = searches().length;
    await fireEvent.click(await dialog.findByText("Change 1 record"));
    await screen.findByText("Row 208");
    expect(removed).toBe(true);
    expect(screen.queryByText("Old row 0")).toBeNull();
    expect(
      searches()
        .slice(before)
        .map((path) => /limit=\d+&offset=\d+/.exec(path)?.[0]),
    ).toEqual(["limit=200&offset=0", "limit=10&offset=200"]);
  });

  it("keeps a selection longer than one page after a change", async () => {
    serve(60, (json) => {
      const { commands } = json as { commands: { node: string }[] };
      return {
        results: commands.map(() => ({ changed: true })),
        nodes: commands.map(({ node }) => ({
          id: node,
          version: 2,
          previous_version: 1,
        })),
      };
    });
    render(CataloguePage);
    await screen.findByText("Row 0");
    await fireEvent.click(screen.getByText("Select", { exact: true }));
    await fireEvent.click(screen.getByText("Select all matches"));
    await screen.findByText("60 selected");
    await fireEvent.click(screen.getByText("Edit…"));
    const dialog = within(await screen.findByRole("dialog"));
    await fireEvent.click(dialog.getByText("Tag"));
    await fireEvent.input(dialog.getByRole("combobox", { name: "Tag" }), {
      target: { value: "kitchen" },
    });
    await fireEvent.click(dialog.getByText("Preview"));
    const before = searches().length;
    await fireEvent.click(await dialog.findByText("Change 60 records"));
    await waitFor(() => expect(searches().length).toBeGreaterThan(before));
    // Long enough for the delayed search that a changed filter would start.
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(searches().slice(before)).toEqual([
      expect.stringContaining("limit=60&offset=0"),
    ]);
    expect(screen.getByText("60 selected")).toBeTruthy();
  });

  it("keeps the selection after a change and undoes a tag on the same records", async () => {
    const batches: { dry_run: boolean; commands: unknown[] }[] = [];
    serve(2, (json) => {
      const batch = json as (typeof batches)[number] & {
        commands: { node: string }[];
      };
      batches.push(batch);
      return {
        results: batch.commands.map(() => ({ changed: true })),
        nodes: batch.commands.map(({ node }) => ({
          id: node,
          version: 2,
          previous_version: 1,
        })),
      };
    });
    render(CataloguePage);
    await screen.findByRole("link", { name: /Row 0/ });
    await fireEvent.click(screen.getByRole("button", { name: "Select" }));
    await fireEvent.click(screen.getByRole("button", { name: "Select all 2" }));
    await fireEvent.click(screen.getByRole("button", { name: "Edit…" }));
    const dialog = within(
      await screen.findByRole("dialog", { name: "Edit 2 records" }),
    );
    await fireEvent.click(dialog.getByRole("button", { name: "Tag" }));
    await fireEvent.input(dialog.getByRole("combobox", { name: "Tag" }), {
      target: { value: "kitchen" },
    });
    await fireEvent.click(dialog.getByRole("button", { name: "Preview" }));
    await fireEvent.click(
      await dialog.findByRole("button", { name: "Change 2 records" }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByText("2 selected")).toBeTruthy();

    const undo = notifyMock.mock.calls.find(
      ([message]) => message === "Changed 2 records.",
    )![3];
    expect(undo.label).toBe("Undo");
    undo.run();
    await waitFor(() => expect(batches).toHaveLength(3));
    expect(batches.map(({ dry_run }) => dry_run)).toEqual([true, false, false]);
    expect(batches[2]!.commands).toEqual([
      {
        op: "remove_tags",
        node: "row-0",
        tags: ["kitchen"],
        expected_version: 2,
      },
      {
        op: "remove_tags",
        node: "row-1",
        tags: ["kitchen"],
        expected_version: 2,
      },
    ]);
  });
});

describe("saved views", { timeout: 20_000 }, () => {
  type View = {
    id: string;
    name: string;
    query: Record<string, unknown>;
    revision: number;
    missing: unknown[];
  };
  const unsorted: View = {
    id: "view-unsorted",
    name: "Unsorted",
    query: { search_mode: "lexical", scope: "items", category_state: "none" },
    revision: 1,
    missing: [],
  };
  const lastSearch = () =>
    new URLSearchParams(
      String(
        apiMock.mock.calls.findLast(([path]) =>
          String(path).startsWith("/catalogue?"),
        )?.[0],
      ).split("?")[1],
    );

  function serve(
    views: View[],
  ): { path: string; method: string; json: View }[] {
    const writes: { path: string; method: string; json: View }[] = [];
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string; json?: View }) => {
        if (!path.startsWith("/catalogue/views")) return base(path, options);
        if (!options?.method) return { views, limit: 50 };
        writes.push({ path, method: options.method, json: options.json! });
        if (options.method === "DELETE") return undefined;
        const before = views.find((view) => path.includes(view.id));
        return {
          missing: [],
          ...before,
          ...options.json,
          revision: (before?.revision ?? 0) + 1,
        };
      },
    );
    return writes;
  }

  it("opens a view with one click and leaves it with another", async () => {
    serve([unsorted]);
    render(CataloguePage);
    const chip = await screen.findByRole("button", { name: "Unsorted" });
    expect(chip.getAttribute("aria-pressed")).toBe("false");
    await fireEvent.click(chip);
    await waitFor(() =>
      expect(lastSearch().get("category_state")).toBe("none"),
    );
    expect(chip.getAttribute("aria-pressed")).toBe("true");
    expect(window.location.search).toContain("category_state=none");
    // Nothing new to save while the view shows exactly what it stores.
    expect(
      screen.queryByRole("button", { name: /Save (this|as|changes)/ }),
    ).toBeNull();

    await fireEvent.click(chip);
    await waitFor(() => expect(lastSearch().has("category_state")).toBe(false));
    expect(chip.getAttribute("aria-pressed")).toBe("false");
  });

  it("never opens a view without its collection filter", async () => {
    const winter: View = {
      id: "view-winter",
      name: "Winter box",
      query: {
        search_mode: "lexical",
        scope: "items",
        q: "lamp",
        collection_id: "winter",
      },
      revision: 1,
      missing: [],
    };
    serve([winter]);
    const base = apiMock.getMockImplementation()!;
    let broken = true;
    apiMock.mockImplementation(async (path: string, options?: unknown) => {
      if (path !== "/collections") return base(path, options);
      if (broken) throw new Error("offline");
      return [{ id: "winter", display_name: "Winter", member_count: 1 }];
    });
    render(CataloguePage);
    const chip = await screen.findByRole("button", { name: "Winter box" });
    await screen.findByText(/Collections unavailable/);
    await fireEvent.click(chip);
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        expect.stringContaining("the collections could not be loaded"),
        "warning",
      ),
    );
    expect(lastSearch().has("q")).toBe(false);
    expect(chip.getAttribute("aria-pressed")).toBe("false");

    // The next click tries the collections again.
    broken = false;
    await fireEvent.click(chip);
    await waitFor(() =>
      expect(lastSearch().get("collection_id")).toBe("winter"),
    );
    expect(chip.getAttribute("aria-pressed")).toBe("true");
    expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull();
  });

  it("closes a view whose collection filter an outage took away", async () => {
    pageStore.set({
      url: new URL("http://localhost/catalogue?q=lamp&collection_id=winter"),
    });
    const writes = serve([
      {
        ...unsorted,
        name: "Winter box",
        query: {
          search_mode: "lexical",
          scope: "items",
          q: "lamp",
          collection_id: "winter",
        },
      },
    ]);
    const base = apiMock.getMockImplementation()!;
    let fail = () => {};
    let broken = true;
    apiMock.mockImplementation(async (path: string, options?: unknown) => {
      if (path !== "/collections") return base(path, options);
      if (broken)
        await new Promise((_, reject) => {
          fail = () => reject(new Error("offline"));
        });
      return [];
    });
    render(CataloguePage);
    const chip = await screen.findByRole("button", { name: "Winter box" });
    await waitFor(() => expect(chip.getAttribute("aria-pressed")).toBe("true"));
    fail();
    await screen.findByText(/Collections unavailable/);
    expect(chip.getAttribute("aria-pressed")).toBe("false");
    // Neither now nor once the collections are back is the rest of the search
    // offered as a change to that view.
    expect(screen.queryByRole("button", { name: /^Save/ })).toBeNull();
    // A search of one's own can be saved as ever.
    await fireEvent.input(screen.getByLabelText("Search catalogue"), {
      target: { value: "torch" },
    });
    await screen.findByRole("button", { name: "Save this search" });
    expect(chip.getAttribute("aria-pressed")).toBe("false");
    broken = false;
    await fireEvent.click(chip);
    await waitFor(() =>
      expect(lastSearch().get("collection_id")).toBe("winter"),
    );
    expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull();
    expect(writes).toEqual([]);
  });

  it("opens the view that was clicked last, not the one that took longer", async () => {
    serve([
      unsorted,
      {
        ...unsorted,
        id: "view-winter",
        name: "Winter box",
        query: { ...unsorted.query, collection_id: "winter" },
      },
    ]);
    const base = apiMock.getMockImplementation()!;
    let arrive = () => {};
    const collections = new Promise<unknown[]>((resolve) => {
      arrive = () => resolve([]);
    });
    apiMock.mockImplementation(async (path: string, options?: unknown) =>
      path === "/collections" ? collections : base(path, options),
    );
    render(CataloguePage);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Winter box" }),
    );
    const chip = screen.getByRole("button", { name: "Unsorted" });
    await fireEvent.click(chip);
    arrive();
    await waitFor(() =>
      expect(lastSearch().get("category_state")).toBe("none"),
    );
    expect(lastSearch().has("collection_id")).toBe(false);
    expect(chip.getAttribute("aria-pressed")).toBe("true");
  });

  it("keeps the opened one of two views with the same search", async () => {
    const writes = serve([
      unsorted,
      { ...unsorted, id: "view-winter", name: "Winter unsorted" },
    ]);
    render(CataloguePage);
    const chip = await screen.findByRole("button", { name: "Winter unsorted" });
    await fireEvent.click(chip);
    await waitFor(() =>
      expect(lastSearch().get("category_state")).toBe("none"),
    );
    expect(chip.getAttribute("aria-pressed")).toBe("true");
    await fireEvent.click(
      screen.getByRole("button", { name: "Rename “Winter unsorted”" }),
    );
    const dialog = within(await screen.findByRole("dialog"));
    await fireEvent.input(dialog.getByRole("textbox", { name: "Name" }), {
      target: { value: "Winter" },
    });
    await fireEvent.click(dialog.getByRole("button", { name: "Save" }));
    await screen.findByRole("button", { name: "Winter" });
    expect(writes.map(({ path }) => path)).toEqual([
      "/catalogue/views/view-winter",
    ]);
  });

  it("renames a view that somebody else changed on the second try", async () => {
    let revision = 1;
    const sent: number[] = [];
    serve([]);
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(
      async (
        path: string,
        options?: { json?: { expected_revision: number; name: string } },
      ) => {
        if (!path.startsWith("/catalogue/views")) return base(path, options);
        if (!options?.json) return { views: [{ ...unsorted, revision }] };
        sent.push(options.json.expected_revision);
        if (sent.length === 1) {
          revision = 2;
          throw new ApiErrorMock("Somebody else changed this view.", 409, null);
        }
        return { ...unsorted, name: options.json.name, revision: 3 };
      },
    );
    render(CataloguePage);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Unsorted" }),
    );
    await fireEvent.click(
      await screen.findByRole("button", { name: "Rename “Unsorted”" }),
    );
    const dialog = within(await screen.findByRole("dialog"));
    await fireEvent.input(dialog.getByRole("textbox", { name: "Name" }), {
      target: { value: "To sort" },
    });
    await fireEvent.click(dialog.getByRole("button", { name: "Save" }));
    await dialog.findByText("Somebody else changed this view.");
    await fireEvent.click(dialog.getByRole("button", { name: "Save" }));
    await screen.findByRole("button", { name: "To sort" });
    expect(sent).toEqual([1, 2]);
  });

  it("saves the words and filters on screen under a name", async () => {
    const writes = serve([]);
    pageStore.set({
      url: new URL("http://localhost/catalogue?q=lamp&tag=kitchen"),
    });
    render(CataloguePage);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Save this search" }),
    );
    const dialog = within(
      await screen.findByRole("dialog", { name: "Save this search" }),
    );
    await fireEvent.input(dialog.getByRole("textbox", { name: "Name" }), {
      target: { value: "Kitchen lamps" },
    });
    await fireEvent.click(dialog.getByRole("button", { name: "Save" }));
    const chip = await screen.findByRole("button", { name: "Kitchen lamps" });
    expect(chip.getAttribute("aria-pressed")).toBe("true");
    expect(writes).toEqual([
      {
        path: "/catalogue/views",
        method: "POST",
        json: {
          id: expect.any(String),
          name: "Kitchen lamps",
          query: {
            q: "lamp",
            search_mode: "lexical",
            scope: "items",
            tag: "kitchen",
          },
        },
      },
    ]);
  });

  it("keeps a view open while its filters change, and saves them over it", async () => {
    const writes = serve([unsorted]);
    render(CataloguePage);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Unsorted" }),
    );
    await fireEvent.click(screen.getByRole("button", { name: "Everything" }));
    await screen.findByRole("button", { name: "Unsorted changed" });
    expect(screen.getByRole("button", { name: "Save as new" })).toBeTruthy();
    await fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await screen.findByRole("button", { name: "Unsorted" });
    expect(writes).toEqual([
      {
        path: "/catalogue/views/view-unsorted",
        method: "PATCH",
        json: {
          expected_revision: 1,
          query: {
            search_mode: "lexical",
            scope: "everything",
            category_state: "none",
          },
        },
      },
    ]);
  });

  it("says what a view filters by that is gone, and still sends the filter", async () => {
    serve([
      {
        ...unsorted,
        name: "Old books",
        query: { search_mode: "lexical", scope: "items", category_id: "gone" },
        missing: [{ field: "category_id", key: null, label: "Books" }],
      },
    ]);
    render(CataloguePage);
    await fireEvent.click(
      await screen.findByRole("button", { name: /Old books/ }),
    );
    expect((await screen.findByText(/no longer in use/)).textContent).toMatch(
      /The category “Books”\s+is no longer in use/,
    );
    await waitFor(() => expect(lastSearch().get("category_id")).toBe("gone"));
  });
});

describe("moving records to Trash", () => {
  it("puts keyboard focus on the next record when the deleted row had it", async () => {
    let rows = [
      record("lamp", "Lamp"),
      record("kettle", "Kettle"),
      record("toaster", "Toaster"),
    ];
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string, options?: unknown) => {
      if (path.startsWith("/catalogue?"))
        return {
          results: rows,
          has_more: false,
          applied_mode: "lexical",
          semantic_state: "not_requested",
          semantic_detail: null,
        };
      if (path === "/catalogue/commands") {
        rows = rows.filter((row) => row.id !== "kettle");
        return {
          nodes: [{ id: "kettle", parent_id: null, version: 2 }],
          results: [{ changed: true }],
        };
      }
      return base(path, options);
    });
    render(CataloguePage);

    const actions = await screen.findByRole("button", {
      name: "Actions for Kettle",
    });
    actions.focus();
    await fireEvent.click(actions);
    await fireEvent.click(
      await screen.findByRole("menuitem", { name: /Delete/ }),
    );
    await fireEvent.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", {
        name: /Move to Trash/,
      }),
    );

    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("link", { name: /Toaster/ }),
      ),
    );
    expect(screen.queryByRole("link", { name: /Kettle/ })).toBeNull();
  });
});

describe("lending from Find", () => {
  it("lends the selection, and leaves the menu alone when one of them cannot be", async () => {
    const lentTo = {
      ...filterDefinitions[0]!,
      id: "lent-to",
      key: "lent_to",
      display_name: "Lent to",
      applicable_kind_keys: ["thing"],
    };
    const lamp = record("lamp", "Lamp");
    const shelf = record("shelf", "Shelf");
    const rows = [
      lamp,
      { ...record("kettle", "Kettle"), attributes: { lent_to: "Tom" } },
      { ...shelf, kind: { ...shelf.kind, key: "shelf" } },
    ];
    const sent: unknown[] = [];
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string, options?: unknown) => {
      if (path.startsWith("/catalogue?"))
        return {
          results: rows,
          has_more: false,
          applied_mode: "lexical",
          semantic_state: "not_requested",
          semantic_detail: null,
        };
      if (path === "/metadata/attribute-definitions") return [lentTo];
      if (path.startsWith("/catalogue/loans"))
        return { items: [], total: 0, borrowers: [] };
      if (path === "/catalogue/commands") {
        sent.push((options as { json: { commands: unknown[] } }).json.commands);
        return { nodes: [], results: [] };
      }
      return base(path, options);
    });
    render(CataloguePage);
    await screen.findByText("Lent to Tom");
    const openMenu = async (name: string) =>
      fireEvent.click(
        screen.getByRole("button", { name: `Actions for ${name}` }),
      );

    await openMenu("Shelf");
    expect(screen.queryByRole("menuitem", { name: /Lend/ })).toBeNull();
    await fireEvent.click(screen.getByLabelText("Select Lamp"));
    await fireEvent.click(screen.getByLabelText("Select Kettle"));
    await openMenu("Kettle");
    await fireEvent.click(
      screen.getByRole("menuitem", { name: "Lend 2 selected…" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Lend 2 records",
    });
    expect(within(dialog).getByRole("note")).toBeTruthy();
    await fireEvent.input(within(dialog).getByLabelText("Lent to"), {
      target: { value: "Anna" },
    });
    await fireEvent.click(within(dialog).getByRole("button", { name: "Lend" }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject([
      { op: "lend", node: "lamp", lent_to: "Anna" },
      { op: "lend", node: "kettle", lent_to: "Anna" },
    ]);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});

describe("scanning in Find", () => {
  const label = "P1:01H8XGJWBWBAQ4ZZZZZZZZZZZZ";
  const answerLabel = (reply: () => unknown) => {
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string, options?: unknown) =>
      path.startsWith("/labels/") ? reply() : base(path, options),
    );
  };

  it("opens what a hand-held scanner typed, and explains a label it cannot", async () => {
    gotoMock.mockReset();
    render(CataloguePage);
    const search = screen.getByLabelText("Search catalogue");
    await fireEvent.input(search, { target: { value: label } });
    answerLabel(() => {
      throw new ApiErrorMock("Label not found", 404, null);
    });
    await fireEvent.keyDown(search, { key: "Enter" });
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "No label like that exists in this workspace.",
        "warning",
      ),
    );
    expect(gotoMock).not.toHaveBeenCalled();
    answerLabel(() => ({ node_id: "box" }));
    await fireEvent.keyDown(search, { key: "Enter" });
    await waitFor(() =>
      expect(gotoMock).toHaveBeenCalledWith("/catalogue/box"),
    );
  });

  it("offers to add a book that no record has", async () => {
    pageStore.set({
      url: new URL("http://localhost/catalogue?q=9780141036144"),
    });
    render(CataloguePage);
    await screen.findByText("This book is not here yet");
    expect(
      screen.getByRole("link", { name: "Add this book" }).getAttribute("href"),
    ).toBe("/capture?mode=book&isbn=9780141036144");
    // Places cannot tell, and neither can a search that failed.
    await fireEvent.click(screen.getByRole("button", { name: "Places" }));
    await screen.findByText("No matches");
    expect(screen.queryByText("This book is not here yet")).toBeNull();
    await fireEvent.click(screen.getByRole("button", { name: "Things" }));
    await screen.findByText("This book is not here yet");
    // Any other number is only a search without a match.
    await fireEvent.input(screen.getByLabelText("Search catalogue"), {
      target: { value: "9780141036145" },
    });
    await screen.findByText("No matches");
  });
});
