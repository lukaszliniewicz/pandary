// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  RecordsImportInspection,
  RecordsImportReport,
} from "$lib/recordsImport";
import RecordsImport from "./RecordsImport.svelte";

const { apiMock, definitionsMock, ApiErrorMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  definitionsMock: vi.fn(),
  ApiErrorMock: class extends Error {
    constructor(
      message: string,
      readonly status: number,
      readonly detail: unknown,
    ) {
      super(message);
    }
  },
}));
vi.mock("$lib/api/client", () => ({ api: apiMock, ApiError: ApiErrorMock }));
vi.mock("$lib/api/referenceData", () => ({ referenceData: definitionsMock }));

const definitions = [
  {
    key: "purchase_price",
    display_name: "Purchase price",
    value_type: "json",
    value_schema: {
      type: "object",
      properties: { amount: {}, currency: {}, basis: {} },
    },
    retired_at: null,
  },
  {
    key: "colour",
    display_name: "Colour",
    value_type: "text",
    value_schema: {},
    retired_at: null,
  },
];
const inspection: RecordsImportInspection = {
  encoding: "utf-8",
  delimiter: ";",
  decimal_comma: true,
  row_count: 2,
  columns: [
    { index: 0, heading: "Thing", samples: ["Lamp", "Chair"], target: null },
    {
      index: 1,
      heading: "Colour",
      samples: ["red"],
      target: "property:colour",
    },
  ],
};
const report: RecordsImportReport = {
  dry_run: true,
  applied: false,
  rows: 2,
  created: 2,
  existing: 0,
  deleted: 0,
  failed: 0,
  warnings: 0,
  new_places: ["House > Garage"],
  new_categories: [],
  new_collections: [],
  new_tags: [],
  issues: [],
  issues_truncated: false,
};

function sent(call: number): Record<string, unknown> {
  const body = apiMock.mock.calls[call]![1].body as FormData;
  expect((body.get("file") as File).name).toBe("list.csv");
  return JSON.parse(String(body.get("options")));
}

async function chooseFile(): Promise<void> {
  render(RecordsImport);
  await fireEvent.change(screen.getByLabelText("CSV file"), {
    target: { files: [new File(["Thing;Colour"], "list.csv")] },
  });
  await screen.findByText("2 rows", { exact: false });
}

const button = (name: string | RegExp) =>
  screen.getByRole("button", { name }) as HTMLButtonElement;

describe("RecordsImport", () => {
  beforeEach(() => {
    apiMock.mockReset();
    definitionsMock.mockReset().mockResolvedValue(definitions);
  });
  afterEach(cleanup);

  it("checks the list with the chosen columns before it offers to import", async () => {
    apiMock
      .mockResolvedValueOnce(structuredClone(inspection))
      .mockResolvedValueOnce(report)
      .mockResolvedValueOnce({ ...report, dry_run: false, applied: true });
    await chooseFile();

    // Without a name there is nothing to check yet.
    expect(button("Check the list").disabled).toBe(true);
    await fireEvent.change(screen.getByRole("combobox", { name: /Thing/ }), {
      target: { value: "name" },
    });
    await fireEvent.click(button("Check the list"));

    expect(await screen.findByText("2 new records")).toBeTruthy();
    expect(screen.getByText("House > Garage")).toBeTruthy();
    expect(apiMock.mock.calls[1]![0]).toBe("/import/records?dry_run=true");
    expect(sent(1)).toMatchObject({
      columns: { 0: "name", 1: "property:colour" },
      delimiter: ";",
      decimal_comma: true,
      create_places: true,
      create_categories: false,
    });

    await fireEvent.click(button("Import 2 records"));
    expect(await screen.findByText("2 records imported")).toBeTruthy();
    expect(apiMock.mock.calls[2]![0]).toBe("/import/records?dry_run=false");
    expect(sent(2)).toEqual(sent(1));
  });

  it("asks for a new check after a choice changes", async () => {
    apiMock
      .mockResolvedValueOnce({
        ...structuredClone(inspection),
        columns: [{ ...inspection.columns[0]!, target: "name" }],
      })
      .mockResolvedValueOnce(report);
    await chooseFile();
    await fireEvent.click(button("Check the list"));
    await screen.findByText("2 new records");

    await fireEvent.click(screen.getByRole("checkbox", { name: /Categories/ }));
    expect(screen.queryByText("2 new records")).toBeNull();
    expect(button("Check the list").disabled).toBe(false);
  });

  it("shows the rows to fix and does not offer to import them", async () => {
    apiMock
      .mockResolvedValueOnce({
        ...structuredClone(inspection),
        columns: [{ ...inspection.columns[0]!, target: "name" }],
      })
      .mockResolvedValueOnce({
        ...report,
        failed: 1,
        created: 1,
        issues: [
          {
            row: 3,
            level: "error",
            column: "Bought",
            message: "“22/12/2026” is not a date.",
          },
        ],
      });
    await chooseFile();
    await fireEvent.click(button("Check the list"));

    expect(await screen.findByText("1 row needs fixing first")).toBeTruthy();
    expect(screen.getByText("Row 3")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Import \d/ })).toBeNull();
  });

  it("does not offer to import while a column is wrong", async () => {
    apiMock
      .mockResolvedValueOnce({
        ...structuredClone(inspection),
        columns: [{ ...inspection.columns[0]!, target: "name" }],
      })
      .mockResolvedValueOnce({
        ...report,
        issues: [
          {
            row: 1,
            level: "error",
            column: "Colour",
            message: "Property “colour” was not found or is retired.",
          },
        ],
      });
    await chooseFile();
    await fireEvent.click(button("Check the list"));

    expect(await screen.findByText("A column needs fixing first")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Import \d/ })).toBeNull();
  });

  it("shows the report when the import itself is refused", async () => {
    apiMock
      .mockResolvedValueOnce({
        ...structuredClone(inspection),
        columns: [{ ...inspection.columns[0]!, target: "name" }],
      })
      .mockResolvedValueOnce(report)
      .mockRejectedValueOnce(
        new ApiErrorMock("Pandary returned 422", 422, {
          detail: { ...report, dry_run: false, failed: 2, created: 0 },
        }),
      );
    await chooseFile();
    await fireEvent.click(button("Check the list"));
    await fireEvent.click(await screen.findByText(/Import 2 records/));

    expect(await screen.findByText("2 rows need fixing first")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says that trying again is safe when the answer got lost", async () => {
    apiMock
      .mockResolvedValueOnce({
        ...structuredClone(inspection),
        columns: [{ ...inspection.columns[0]!, target: "name" }],
      })
      .mockResolvedValueOnce(report)
      .mockRejectedValueOnce(new Error("Pandary did not answer in time."));
    await chooseFile();
    await fireEvent.click(button("Check the list"));
    await fireEvent.click(await screen.findByText(/Import 2 records/));

    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain(
        "You can safely try again",
      ),
    );
    expect(button("Import 2 records").disabled).toBe(false);
  });

  it("gives every import a tag of its own", async () => {
    vi.useFakeTimers({
      toFake: ["Date"],
      now: new Date(2026, 11, 22, 9, 5, 7),
    });
    try {
      const named = {
        ...inspection,
        columns: [{ ...inspection.columns[0]!, target: "name" }],
      };
      apiMock
        .mockResolvedValueOnce(structuredClone(named))
        .mockResolvedValueOnce(report)
        .mockResolvedValueOnce({ ...report, dry_run: false, applied: true })
        .mockResolvedValueOnce(structuredClone(named))
        .mockResolvedValueOnce(report);
      await chooseFile();
      await fireEvent.click(button("Check the list"));
      await fireEvent.click(await screen.findByText(/Import 2 records/));
      await screen.findByText("2 records imported");
      expect(sent(2).tag_all).toBe("imported 2026-12-22 09:05:07");

      vi.setSystemTime(new Date(2026, 11, 22, 9, 5, 40));
      await fireEvent.click(button("Import another file"));
      await fireEvent.change(screen.getByLabelText("CSV file"), {
        target: { files: [new File(["Thing"], "list.csv")] },
      });
      await fireEvent.click(
        await screen.findByRole("button", { name: "Check the list" }),
      );
      expect(sent(4).tag_all).toBe("imported 2026-12-22 09:05:40");
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps a tag somebody typed when they choose a corrected file", async () => {
    const named = {
      ...inspection,
      columns: [{ ...inspection.columns[0]!, target: "name" }],
    };
    apiMock
      .mockResolvedValueOnce(structuredClone(named))
      .mockResolvedValueOnce(structuredClone(named))
      .mockResolvedValueOnce(report);
    await chooseFile();
    await fireEvent.input(screen.getByLabelText(/Tag for every new record/), {
      target: { value: "garage" },
    });
    await fireEvent.change(screen.getByLabelText("CSV file"), {
      target: { files: [new File(["Thing;Colour"], "list.csv")] },
    });
    await waitFor(() => expect(button("Check the list").disabled).toBe(false));
    await fireEvent.click(button("Check the list"));
    expect(sent(2).tag_all).toBe("garage");
  });

  it("shows the encoding in use when another one is refused", async () => {
    apiMock
      .mockResolvedValueOnce({
        ...structuredClone(inspection),
        encoding: "windows-1250",
      })
      .mockRejectedValueOnce(new Error("The file is not valid UTF-8 text."));
    await chooseFile();
    expect(screen.getByText(/so Pandary guessed/)).toBeTruthy();

    const encoding = screen.getByLabelText<HTMLSelectElement>("Text encoding");
    await fireEvent.change(encoding, { target: { value: "utf-8" } });
    expect((await screen.findByRole("alert")).textContent).toContain(
      "not valid UTF-8",
    );
    expect(encoding.value).toBe("windows-1250");
  });

  it("leaves out a suggestion it cannot show", async () => {
    definitionsMock.mockRejectedValue(new Error("offline"));
    apiMock
      .mockResolvedValueOnce({
        ...structuredClone(inspection),
        columns: [
          { ...inspection.columns[0]!, target: "name" },
          inspection.columns[1]!,
        ],
      })
      .mockResolvedValueOnce(report);
    await chooseFile();
    expect(screen.getByRole("alert").textContent).toContain(
      "Your properties could not be loaded",
    );
    await fireEvent.click(button("Check the list"));
    expect(sent(1).columns).toEqual({ 0: "name" });
  });
});
