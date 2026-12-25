import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiMock, ApiErrorMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  ApiErrorMock: class extends Error {
    constructor(
      message: string,
      readonly status: number,
    ) {
      super(message);
    }
  },
}));
vi.mock("$lib/api/client", () => ({ api: apiMock, ApiError: ApiErrorMock }));

const { findLabelled, isLabelPayload, readScan } = await import("./scan");

describe("what a code is", () => {
  it.each([
    ["P1:01H8XGJWBWBAQ4ZZZZZZZZZZZZ", "label"],
    [" p1:01h8xgjwbwbaq4zzzzzzzzzzzz ", "label"],
    ["pandary:v1:0199c7a0-0000-7000-8000-000000000001", "label"],
    ["0199c7a0-0000-7000-8000-000000000001", "label"],
    ["3F0GH-8KJ2M-U", "label"],
    ["9780141036144", "isbn"],
    // A wrong check digit is no book, and neither is a tin of beans.
    ["9780141036145", "barcode"],
    ["5000157024671", "barcode"],
    ["https://example.com/9780141036144", "other"],
    ["hello", "other"],
  ])("reads %s as %s", (text, kind) => {
    expect(readScan(text).kind).toBe(kind);
  });

  it("only takes a full payload typed by a hand-held scanner for a label", () => {
    expect(isLabelPayload("P1:01H8XGJWBWBAQ4ZZZZZZZZZZZZ")).toBe(true);
    expect(isLabelPayload("P1: the first box")).toBe(false);
    expect(isLabelPayload("3F0GH-8KJ2M-U")).toBe(false);
  });
});

describe("finding what a label is on", () => {
  beforeEach(() => apiMock.mockReset());

  it("asks for the code as it was scanned", async () => {
    apiMock.mockResolvedValue({ node_id: "box" });
    expect(await findLabelled("P1:A/B")).toEqual({ nodeId: "box" });
    expect(apiMock).toHaveBeenCalledWith("/labels/P1%3AA%2FB");
  });

  it("explains a free label, an unknown one and a failed lookup", async () => {
    apiMock.mockResolvedValueOnce({ node_id: null });
    expect(await findLabelled("x")).toEqual({
      problem: "This label is not attached to anything yet.",
    });
    apiMock.mockRejectedValueOnce(new ApiErrorMock("Label not found", 404));
    expect(await findLabelled("x")).toEqual({
      problem: "No label like that exists in this workspace.",
    });
    apiMock.mockRejectedValueOnce(new TypeError("offline"));
    expect(await findLabelled("x")).toEqual({
      problem: "The label could not be looked up just now. Try again.",
    });
  });
});
