// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fetchPublicPairingUri } from "$lib/helpPairingQr";
import HelpPage from "./+page.svelte";

vi.mock("$lib/helpPairingQr", () => ({
  fetchPublicPairingUri: vi.fn(async () => null),
}));

const clipboardDescriptor = Object.getOwnPropertyDescriptor(
  navigator,
  "clipboard",
);
beforeEach(() => {
  vi.mocked(fetchPublicPairingUri).mockReset().mockResolvedValue(null);
});
afterEach(() => {
  cleanup();
  if (clipboardDescriptor)
    Object.defineProperty(navigator, "clipboard", clipboardDescriptor);
  else delete (navigator as { clipboard?: unknown }).clipboard;
});

describe("connection help", () => {
  it("puts phone setup first and exposes the remaining guidance as accessible accordions", () => {
    render(HelpPage);

    const sections = document.querySelectorAll("details");
    expect(sections.length).toBeGreaterThanOrEqual(7);
    expect(document.querySelectorAll("summary").length).toBe(sections.length);
    expect(screen.getByText("Connect a phone")).toBeTruthy();
    expect(
      screen
        .getByRole("link", { name: /Account → Connect a phone/ })
        .getAttribute("href"),
    ).toBe("/account#connect-phone");

    const summaries = Array.from(sections).map(
      (section) => section.querySelector("summary")?.textContent,
    );
    expect(summaries[0]).toContain("Connect a phone");
    expect(screen.getByText(/Download local CA certificate/)).toBeTruthy();
    expect(screen.getAllByText(/public TLS explicitly/).length).toBeGreaterThan(
      0,
    );
  });

  it("allows the help reader to expand a collapsed section without scripting", async () => {
    render(HelpPage);

    const localHttps = screen.getByText("Local HTTPS without public DNS");
    const details = localHttps.closest("details");
    expect(details).not.toBeNull();
    expect(details?.open).toBe(false);

    await fireEvent.click(localHttps);
    expect(details?.open).toBe(true);
    expect(
      screen.getByText(/Discovery is a convenience, not proof/),
    ).toBeTruthy();
  });
  it("keeps root server resources separate from app navigation and locks a pending copy", async () => {
    const uri = "pandary://pair/?v=1&origin=https%3A%2F%2Fpandary.local";
    vi.mocked(fetchPublicPairingUri).mockResolvedValueOnce(uri);
    let rejectCopy!: (error: Error) => void;
    const copy = vi.fn(
      () =>
        new Promise<void>((_, reject) => {
          rejectCopy = reject;
        }),
    );
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: copy },
    });
    render(HelpPage);
    const button = await screen.findByRole("button", {
      name: "Copy pairing URI",
    });
    const download = screen.getByRole("link", {
      name: "Download pairing file",
    });
    expect(download.getAttribute("href")).toBe("/pandary-pairing.txt");
    expect(download.getAttribute("rel")).toBe("external");
    expect(
      screen
        .getByRole("link", { name: /Download local CA certificate/ })
        .getAttribute("href"),
    ).toBe("/pandary-local-ca.pem");
    await fireEvent.click(button);
    expect(button.hasAttribute("disabled")).toBe(true);
    button.click();
    expect(copy).toHaveBeenCalledTimes(1);
    expect(copy).toHaveBeenCalledWith(uri);
    rejectCopy(new Error("Clipboard denied"));
    await screen.findByText(/Copy is unavailable here/);
    expect(button.hasAttribute("disabled")).toBe(false);
    copy.mockResolvedValueOnce(undefined);
    await fireEvent.click(button);
    await screen.findByText("Pairing URI copied.");
    expect(copy).toHaveBeenCalledTimes(2);
  });

  it("aborts its public pairing read on teardown", async () => {
    vi.mocked(fetchPublicPairingUri).mockImplementationOnce(
      async (_fetcher, signal) => {
        await new Promise<void>((resolve) =>
          signal?.addEventListener("abort", () => resolve(), { once: true }),
        );
        return null;
      },
    );
    const view = render(HelpPage);
    await waitFor(() => expect(fetchPublicPairingUri).toHaveBeenCalledTimes(1));
    const signal = vi.mocked(fetchPublicPairingUri).mock.calls[0]?.[1];
    expect(signal?.aborted).toBe(false);
    view.unmount();
    expect(signal?.aborted).toBe(true);
  });
});
