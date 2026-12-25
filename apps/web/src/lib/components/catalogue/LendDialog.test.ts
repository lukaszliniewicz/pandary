// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import LendDialog from "./LendDialog.svelte";
import { ApiError } from "$lib/api/client";
import { localToday } from "$lib/dueDates";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock("$lib/api/client", async (original) => ({
  ...(await original<typeof import("$lib/api/client")>()),
  api: apiMock,
}));

const drill = { id: "drill", title: "Drill" };
const sent = () =>
  apiMock.mock.calls
    .filter(([path]) => path === "/catalogue/commands")
    .map(([, request]) => request.json);
const type = (label: string, value: string) =>
  fireEvent.input(screen.getByLabelText(label), { target: { value } });

beforeEach(() => {
  apiMock.mockReset();
  apiMock.mockImplementation(async (path: string) =>
    path === "/catalogue/commands"
      ? { nodes: [] }
      : { items: [], total: 0, borrowers: ["Anna", "Tom"] },
  );
});
afterEach(() => cleanup());

describe("lending", () => {
  it("asks who, takes today, and leaves the return date open", async () => {
    const onlent = vi.fn();
    const { container } = render(LendDialog, {
      records: [drill],
      onclose: vi.fn(),
      onlent,
      onstale: vi.fn(),
    });
    const lend = screen.getByRole("button", { name: "Lend" });
    expect((lend as HTMLButtonElement).disabled).toBe(true);
    await waitFor(() =>
      expect(
        [...container.ownerDocument.querySelectorAll("datalist option")].map(
          (option) => option.getAttribute("value"),
        ),
      ).toEqual(["Anna", "Tom"]),
    );
    await type("Lent to", "  Anna ");
    await fireEvent.click(lend);
    await waitFor(() => expect(onlent).toHaveBeenCalledWith("Anna"));
    expect(sent()[0].commands).toEqual([
      {
        op: "lend",
        node: "drill",
        lent_to: "Anna",
        lent_on: localToday(),
        due_back: null,
      },
    ]);
  });

  it("refuses a return before the loan", async () => {
    render(LendDialog, {
      records: [drill],
      onclose: vi.fn(),
      onlent: vi.fn(),
      onstale: vi.fn(),
    });
    await type("Lent to", "Anna");
    await type("Since", "2026-12-20");
    await type("Due back, if agreed", "2026-12-01");
    expect(screen.getByRole("alert").textContent).toContain(
      "before the day it was lent",
    );
    expect(
      (screen.getByRole("button", { name: "Lend" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
  });

  it("starts from the loan it corrects", async () => {
    render(LendDialog, {
      records: [drill],
      loan: { lentTo: "Anna", lentOn: null, dueBack: "2027-01-10" },
      onclose: vi.fn(),
      onlent: vi.fn(),
      onstale: vi.fn(),
    });
    expect((screen.getByLabelText("Since") as HTMLInputElement).value).toBe("");
    await type("Lent to", "Tom");
    await fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(sent()[0].commands[0]).toMatchObject({
      lent_to: "Tom",
      lent_on: null,
      due_back: "2027-01-10",
    });
  });

  it("does not replace a loan made since the record was read", async () => {
    const onlent = vi.fn();
    const onstale = vi.fn();
    render(LendDialog, {
      records: [{ ...drill, version: 7 }],
      loan: { lentTo: "Anna", lentOn: null, dueBack: null },
      onclose: vi.fn(),
      onlent,
      onstale,
    });
    apiMock.mockImplementationOnce(async () => {
      throw new ApiError("Version conflict", 409, null);
    });
    await fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onstale).toHaveBeenCalled());
    expect(sent()[0].commands[0]).toMatchObject({ expected_version: 7 });
    expect(onlent).not.toHaveBeenCalled();
  });

  it("says what a selection already lent loses, and repeats a lost save safely", async () => {
    render(LendDialog, {
      records: [
        { ...drill, lentTo: "Tom" },
        { id: "saw", title: "Saw" },
      ],
      onclose: vi.fn(),
      onlent: vi.fn(),
      onstale: vi.fn(),
    });
    expect(screen.getByRole("note").textContent).toMatch(
      /1 of them\s+is lent out already/,
    );
    await type("Lent to", "Anna");
    const suggestions = apiMock.getMockImplementation()!;
    apiMock.mockImplementationOnce(async () => {
      throw new Error("No connection");
    });
    await fireEvent.click(screen.getByRole("button", { name: "Lend" }));
    await screen.findByText("No connection");
    apiMock.mockImplementation(suggestions);
    await fireEvent.click(screen.getByRole("button", { name: "Lend" }));
    await waitFor(() => expect(sent()).toHaveLength(2));
    expect(sent()[1]).toEqual(sent()[0]);
    expect(sent()[0].commands).toHaveLength(2);
  });
});
