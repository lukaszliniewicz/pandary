// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import WorkspaceExport from "./WorkspaceExport.svelte";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock("$lib/api/client", () => ({ api: apiMock }));

const summary = {
  records: 391,
  archived_records: 1,
  evidence: 640,
  files: 639,
  file_bytes: 2_522_000_000,
};

describe("WorkspaceExport", () => {
  beforeEach(() => {
    apiMock.mockReset();
    // jsdom cannot navigate; the link itself is what matters here.
    document.addEventListener("click", preventNavigation);
  });
  afterEach(() => {
    document.removeEventListener("click", preventNavigation);
    cleanup();
  });

  function preventNavigation(event: Event): void {
    if ((event.target as Element).closest("a")) event.preventDefault();
  }

  it("shows what the export holds before anyone downloads it", async () => {
    apiMock.mockResolvedValue(summary);
    render(WorkspaceExport);

    expect(await screen.findByText(/391 records/)).toBeTruthy();
    expect(screen.getByText(/639 files, about 2\.5 GB/)).toBeTruthy();
    expect(apiMock).toHaveBeenCalledWith("/export/workspace/summary");
    expect(screen.getByRole("link", { name: "Download" })).toHaveProperty(
      "pathname",
      "/api/v1/export/workspace",
    );
  });

  it("leaves the files out when asked and says that the download began", async () => {
    apiMock.mockResolvedValue(summary);
    render(WorkspaceExport);
    const link = (await screen.findByRole("link", {
      name: "Download",
    })) as HTMLAnchorElement;
    expect(link.search).toBe("?files=true");

    await fireEvent.click(
      screen.getByRole("radio", { name: /Records, notes and text only/ }),
    );
    expect(link.search).toBe("?files=false");

    await fireEvent.click(link);
    expect(
      screen.getByText(/Your browser is downloading the export/),
    ).toBeTruthy();
  });

  it("offers a retry when the size cannot be read", async () => {
    apiMock
      .mockRejectedValueOnce(new Error("The server is busy"))
      .mockResolvedValueOnce(summary);
    render(WorkspaceExport);

    expect((await screen.findByRole("alert")).textContent).toContain(
      "The server is busy",
    );
    expect(screen.queryByRole("link", { name: "Download" })).toBeNull();
    await fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText(/391 records/)).toBeTruthy();
  });
});
