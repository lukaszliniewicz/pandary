// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import CatalogueValueInput from "./CatalogueValueInput.svelte";
const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock("$lib/api/client", () => ({ api: apiMock }));
beforeEach(() => {
  vi.useFakeTimers();
  apiMock.mockReset();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("discards earlier suggestions when filter context changes and ignores failures after unmount", async () => {
  let resolveOld!: (value: unknown) => void;
  let rejectNew!: (reason: Error) => void;
  apiMock
    .mockImplementationOnce(
      () => new Promise((resolve) => (resolveOld = resolve)),
    )
    .mockImplementationOnce(
      () => new Promise((_, reject) => (rejectNew = reject)),
    );
  const { rerender, container, unmount } = render(CatalogueValueInput, {
    props: {
      label: "Colour",
      context: "location_id=old",
      propertyKey: "colour",
    },
  });
  await fireEvent.focus(screen.getByRole("combobox", { name: "Colour" }));
  await vi.advanceTimersByTimeAsync(250);
  await rerender({
    label: "Colour",
    context: "location_id=new",
    propertyKey: "colour",
  });
  await vi.advanceTimersByTimeAsync(250);
  resolveOld({ suggestions: [{ value: "old private value", count: 1 }] });
  await vi.advanceTimersByTimeAsync(0);
  expect(container.querySelectorAll("option")).toHaveLength(0);
  expect(String(apiMock.mock.calls[1][0])).toContain("location_id=new");
  unmount();
  rejectNew(new Error("Obsolete"));
  await vi.advanceTimersByTimeAsync(0);
  expect(screen.queryByRole("status")).toBeNull();
});
