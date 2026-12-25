// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { CropDerivativeStatus as CropDerivativeStatusValue } from "$lib/api/types";
import CropDerivativeStatus from "./CropDerivativeStatus.svelte";

function status(
  state: CropDerivativeStatusValue["state"],
  overrides: Partial<CropDerivativeStatusValue> = {},
): CropDerivativeStatusValue {
  return {
    state,
    lineage_event_id: "lineage-1",
    source_media_id: "source-media-1",
    derivative_media_id: state === "ready" ? "derivative-media-1" : null,
    active_representative: true,
    outbox_event_id: null,
    outbox_state: null,
    attempts: 0,
    retry_generation: 0,
    next_attempt_at: null,
    failure_code: null,
    retryable: false,
    ...overrides,
  };
}

afterEach(cleanup);

describe("CropDerivativeStatus", () => {
  it("uses honest, distinct copy for each operational state", () => {
    const cases: Array<{
      value: CropDerivativeStatusValue;
      expected: RegExp;
    }> = [
      {
        value: status("pending"),
        expected:
          /original image remains available while the crop is prepared/i,
      },
      {
        value: status("ready"),
        expected: /requested crop is ready and is this record’s current cover/i,
      },
      {
        value: status("ready", { active_representative: false }),
        expected: /not this record’s current cover/i,
      },
      {
        value: status("fallback", { retryable: false }),
        expected: /original image remains available; check activity/i,
      },
      {
        value: status("fallback", { retryable: true }),
        expected: /retry the crop from Activity/i,
      },
      {
        value: status("superseded"),
        expected: /crop preparation is no longer needed/i,
      },
    ];

    for (const entry of cases) {
      const view = render(CropDerivativeStatus, { status: entry.value });
      expect(screen.getByText(entry.expected)).toBeTruthy();
      view.unmount();
    }
  });

  it("offers Activity only as a general destination and refreshes only when asked", async () => {
    const refresh = vi.fn();
    render(CropDerivativeStatus, {
      status: status("pending", { outbox_event_id: "delivery-1" }),
      onrefresh: refresh,
    });

    expect(
      screen.getByRole("link", { name: "Open Activity" }).getAttribute("href"),
    ).toBe("/activity");
    await fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(refresh).toHaveBeenCalledTimes(1);
  });
  it("keeps refresh authority in its caller and reflects the supplied busy state", async () => {
    const refresh = vi.fn();
    const view = render(CropDerivativeStatus, {
      status: status("pending"),
      refreshing: true,
      onrefresh: refresh,
    });
    const button = screen.getByRole("button", { name: "Refreshing" });
    expect(button.hasAttribute("disabled")).toBe(true);
    expect(screen.getByRole("status").getAttribute("aria-busy")).toBe("true");
    button.click();
    expect(refresh).not.toHaveBeenCalled();
    await view.rerender({
      status: status("ready", { active_representative: false }),
      refreshing: false,
      onrefresh: undefined,
    });
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
    expect(
      screen.getByRole("heading", { name: "The crop is ready to use" }),
    ).toBeTruthy();
  });
});
