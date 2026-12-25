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
import ValuesPage from "./+page.svelte";
import PrintPage from "./print/+page.svelte";

const { apiMock, notifyMock, gotoMock, address } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  notifyMock: vi.fn(),
  gotoMock: vi.fn(),
  address: {} as { go: (path: string) => void },
}));
vi.mock("$app/navigation", () => ({ goto: gotoMock }));
vi.mock("$app/paths", () => ({
  resolve: (path: string, params?: Record<string, string>) =>
    path.replace("[id]", params?.id ?? ""),
}));
vi.mock("$app/state", async () => {
  const { fromStore, writable } = await import("svelte/store");
  const url = writable(new URL("https://pandary.test/values"));
  address.go = (path) => url.set(new URL(path, "https://pandary.test"));
  const tracked = fromStore(url);
  return {
    page: {
      get url() {
        return tracked.current;
      },
    },
  };
});
vi.mock("$lib/api/client", () => ({
  api: apiMock,
  mediaUrl: (id: string) => `/media/${id}`,
}));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/stores/auth", async () => {
  const { readable } = await import("svelte/store");
  return {
    authState: readable({ session: { workspace: { name: "Our home" } } }),
  };
});

const sum = (amount?: string, records = 1, estimates = 0) => ({
  amounts: amount ? [{ currency: "PLN", amount }] : [],
  records: amount ? records : 0,
  estimates,
});
const group = (overrides: Record<string, unknown>) => ({
  kind: "group",
  id: "house",
  name: "House",
  records: 1,
  purchase_price: sum("10"),
  resale_value: sum(),
  ...overrides,
});
const record = (overrides: Record<string, unknown>) => ({
  node_id: "camera",
  name: "Camera",
  kind_key: "item",
  kind_name: "Item",
  code: null,
  place: ["House", "Desk"],
  representative_media_id: null,
  brand: null,
  model: null,
  serial_number: null,
  purchase_date: null,
  purchase_price: {
    amount: "1200.5",
    currency: "PLN",
    basis: "evidence",
    as_of: null,
  },
  resale_value: null,
  ...overrides,
});
let values: Record<string, unknown>;
let records: Record<string, unknown>[];
let missing: Record<string, unknown>[];
let receipt: Record<string, unknown>;

beforeEach(() => {
  localStorage.clear();
  apiMock.mockReset();
  notifyMock.mockReset();
  gotoMock.mockReset();
  address.go("/values");
  values = {
    columns: [
      { key: "purchase_price", name: "Purchase price" },
      { key: "resale_value", name: "Resale value" },
    ],
    total: {
      records: 3,
      purchase_price: sum("1210.5", 2),
      resale_value: sum("900", 2, 1),
    },
    groups: [
      group({ purchase_price: sum("10"), resale_value: sum("900", 2, 1) }),
      group({ id: "shed", name: "Shed", purchase_price: sum("1200.5") }),
      group({ kind: "rest", id: null, name: null }),
    ],
    overlapping: false,
    missing: 2,
    suggested: 1,
    place: [],
    category: [],
    collection: null,
  };
  records = [record({}), record({ node_id: "pen", name: null, place: [] })];
  missing = [
    record({ node_id: "vase", name: "Vase", purchase_price: null }),
    record({ node_id: "rug", name: "Rug", purchase_price: null }),
  ];
  receipt = { results: [{ changed: true }] };
  apiMock.mockImplementation(async (path: string) => {
    if (path === "/catalogue/commands") return receipt;
    if (path.startsWith("/catalogue/values/records")) {
      const items = path.includes("missing=true") ? missing : records;
      return { items, total: items.length };
    }
    return values;
  });
});
afterEach(() => cleanup());

const asked = (part: string) =>
  apiMock.mock.calls
    .map(([path]) => path as string)
    .filter((path) => path.includes(part));
const rowNames = () =>
  within(screen.getByRole("table"))
    .getAllByRole("rowheader")
    .map((cell) => cell.querySelector("a")?.textContent?.trim())
    .filter(Boolean);

describe("Values", () => {
  it("shows the total, a row per place, and what does not count yet", async () => {
    render(ValuesPage);
    const table = await screen.findByRole("table");
    const total = within(table).getByRole("row", { name: /^Total/ });
    expect(total.textContent).toContain("1,210.50 PLN");
    expect(total.textContent).toContain("900.00 PLN");
    expect(total.textContent).toContain("1 estimate");
    expect(rowNames()).toEqual(["House", "Shed", "No place"]);
    expect(
      within(table).getByRole("link", { name: "House" }).getAttribute("href"),
    ).toBe("/values?location_id=house");
    expect(
      within(table)
        .getByRole("link", { name: "No place" })
        .getAttribute("href"),
    ).toBe("/values?rest=1");
    expect(
      screen.getByText(
        /1 record has a suggested value that does not count yet/,
      ),
    ).toBeTruthy();
    expect(screen.getByRole("link", { name: "CSV" }).getAttribute("href")).toBe(
      "/api/v1/export/records.csv?valued=true",
    );
    const list = screen.getByRole("region", { name: "Records" });
    expect(await within(list).findByText("Unnamed (Item)")).toBeTruthy();
    expect(within(list).getAllByText(/1,200\.50/)).toHaveLength(2);
  });

  it("sorts by an amount and adds up by something else", async () => {
    render(ValuesPage);
    await screen.findByRole("table");
    await fireEvent.click(
      screen.getByRole("button", { name: "Purchase price" }),
    );
    expect(rowNames()[0]).toBe("Shed");
    await fireEvent.click(screen.getByRole("button", { name: "Categories" }));
    expect(gotoMock.mock.calls[0][0]).toBe("/values?by=category");
    address.go("/values?by=category");
    await waitFor(() => expect(asked("group_by=category")).toHaveLength(1));
  });

  it("goes into what has no place, without a file that would hold more", async () => {
    address.go("/values?rest=1");
    render(ValuesPage);
    const total = await screen.findByRole("row", { name: /^Total/ });
    expect(total.textContent).toContain("10.00 PLN");
    expect(total.textContent).not.toContain("1,210.50");
    expect(screen.queryByRole("link", { name: "CSV" })).toBeNull();
    expect(
      screen.getByRole("link", { name: "List to print" }).getAttribute("href"),
    ).toBe("/values/print?rest=1");
    await waitFor(() => expect(asked("rest_of=place")).toHaveLength(1));
  });

  it("shows where it is, with a way back", async () => {
    values.place = [
      { id: "house", name: "House" },
      { id: "desk", name: null },
    ];
    address.go("/values?location_id=desk&by=category");
    render(ValuesPage);
    const trail = await screen.findByRole("navigation", {
      name: "What these values cover",
    });
    expect(
      within(trail)
        .getAllByRole("link")
        .map((link) => link.getAttribute("href")),
    ).toEqual(["/values?by=category", "/values?location_id=house&by=category"]);
    expect(within(trail).getByText("Unnamed place")).toBeTruthy();
  });

  it("starts with the things to give a value when none has one", async () => {
    values.total = { records: 0, purchase_price: sum(), resale_value: sum() };
    values.groups = [];
    values.suggested = 0;
    render(ValuesPage);
    expect(await screen.findByText("No values yet")).toBeTruthy();
    const price = await screen.findByRole("textbox", {
      name: "Purchase price of Vase",
    });
    // An ambiguous amount and a missing currency are both refused.
    await fireEvent.input(price, { target: { value: "1.200" } });
    await fireEvent.submit(price.closest("form")!);
    expect(notifyMock.mock.lastCall![0]).toContain("Type an amount");
    await fireEvent.input(price, { target: { value: "1 200,5" } });
    await fireEvent.submit(price.closest("form")!);
    expect(notifyMock.mock.lastCall![0]).toContain("Type the currency");
    expect(asked("commands")).toHaveLength(0);

    await fireEvent.input(screen.getByRole("textbox", { name: "Currency" }), {
      target: { value: "pln" },
    });
    await fireEvent.submit(price.closest("form")!);
    expect(await screen.findByText("1,200.50 PLN")).toBeTruthy();
    const [, sent] = apiMock.mock.calls.find(
      ([path]) => path === "/catalogue/commands",
    )!;
    expect(sent.json.commands).toEqual([
      {
        op: "set_property",
        node: "vase",
        key: "purchase_price",
        value: { amount: "1200.5", currency: "PLN", basis: "user_provided" },
        only_if_empty: true,
      },
    ]);
    // The totals are read again, and the list stays to be worked through.
    await waitFor(() => expect(asked("/catalogue/values?")).toHaveLength(2));
    expect(
      screen.getByRole("textbox", { name: "Purchase price of Rug" }),
    ).toBeTruthy();
    expect(localStorage.getItem("pandary.values.currency")).toBe("PLN");
  });

  it("leaves a value alone that somebody else has just given", async () => {
    values.total = { records: 0, purchase_price: sum(), resale_value: sum() };
    values.groups = [];
    localStorage.setItem("pandary.values.currency", "EUR");
    receipt = { results: [{ changed: false, kept_confirmed: true }] };
    render(ValuesPage);
    const price = await screen.findByRole("textbox", {
      name: "Purchase price of Rug",
    });
    await fireEvent.input(price, { target: { value: "5" } });
    await fireEvent.submit(price.closest("form")!);
    await waitFor(() =>
      expect(notifyMock.mock.lastCall?.[0]).toContain("elsewhere"),
    );
    expect(screen.queryByText(/5\.00 EUR/)).toBeNull();
  });

  it("says that the values could not be read, and tries again", async () => {
    apiMock.mockRejectedValueOnce(new Error("The server is away."));
    render(ValuesPage);
    expect(await screen.findByText("The server is away.")).toBeTruthy();
    expect(screen.queryByText("No values yet")).toBeNull();
    await fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("table")).toBeTruthy();
  });
});

describe("The list to print", () => {
  // Searching 500 rows by role takes jsdom seconds, so this reads the table itself.
  const rows = (container: HTMLElement, selector: string) =>
    [...container.querySelectorAll(selector)].map((row) =>
      row.textContent?.replace(/\s+/g, " ").trim(),
    );

  it("reads every page and adds up the rows it prints", async () => {
    const all = Array.from({ length: 500 }, (_, index) =>
      record({ node_id: `n${index}`, name: `Thing ${index}` }),
    );
    all.push(
      record({
        node_id: "lamp",
        name: "Lamp",
        place: [],
        brand: "Anta",
        serial_number: "7",
        purchase_date: "2024-05-01",
        resale_value: {
          amount: "3",
          currency: "EUR",
          basis: "estimate",
          as_of: "2025-01-02",
        },
      }),
    );
    apiMock.mockImplementation(async (path: string) => {
      if (!path.startsWith("/catalogue/values/records")) return values;
      const offset = path.endsWith("offset=0") ? 0 : 500;
      return { items: all.slice(offset, offset + 500), total: 501 };
    });
    const print = vi.spyOn(window, "print").mockImplementation(() => {});
    const { container } = render(PrintPage);
    await waitFor(() => expect(rows(container, ".place")).toHaveLength(2), {
      timeout: 4000,
    });
    expect(asked("/records")).toEqual([
      "/catalogue/values/records?limit=500&offset=0",
      "/catalogue/values/records?limit=500&offset=500",
    ]);
    expect(rows(container, ".place")).toEqual([
      "House › Desk",
      "Loose / unassigned",
    ]);
    const lamp = rows(container, "tr").find((row) => row?.includes("Lamp"));
    expect(lamp).toContain("Anta · Serial no. 7 · Bought 1 May 2024");
    expect(lamp).toContain("estimate");
    expect(rows(container, ".subtotal")[0]).toContain("600,250.00 PLN");
    // Whatever the first answer said, the total is that of the rows above it.
    const [total] = rows(container, ".total tr");
    expect(total).toContain("601,450.50 PLN");
    expect(total).toContain("3.00 EUR");
    expect(rows(container, "header")[0]).toContain("Our home");
    expect(rows(container, "header")[0]).toContain("501 records");
    await fireEvent.click(screen.getByText(/Print or save/));
    expect(print).toHaveBeenCalledOnce();
  });

  it("reads the list again when it changed while it was being read", async () => {
    let answers = 0;
    apiMock.mockImplementation(async (path: string) => {
      if (!path.startsWith("/catalogue/values/records")) return values;
      answers += 1;
      return { items: answers < 2 ? records.slice(1) : records, total: 2 };
    });
    render(PrintPage);
    expect(await screen.findByText("Camera")).toBeTruthy();
    expect(answers).toBe(2);
    cleanup();

    apiMock.mockImplementation(async (path: string) =>
      path.startsWith("/catalogue/values/records")
        ? { items: records, total: 3 }
        : values,
    );
    render(PrintPage);
    expect(await screen.findByText(/The records keep changing/)).toBeTruthy();
    expect(screen.queryByText("Camera")).toBeNull();
  });

  it("waits for the photos before it prints", async () => {
    records = [record({ representative_media_id: "photo" })];
    const { container } = render(PrintPage);
    const button = await screen.findByRole("button", {
      name: /Loading photos/,
    });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    await fireEvent.load(container.querySelector("img")!);
    expect(screen.getByRole("button", { name: /Print or save/ })).toBeTruthy();
  });
});
