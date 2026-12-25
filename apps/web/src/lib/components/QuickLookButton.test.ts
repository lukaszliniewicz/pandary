// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { afterEach, describe, expect, it } from "vitest";
import QuickLookButton from "./QuickLookButton.svelte";

afterEach(cleanup);

describe("QuickLookButton", () => {
  it("enlarges the photo in place and hands focus back on close", async () => {
    render(QuickLookButton, { mediaId: "media-1", title: "Desk lamp" });
    const button = screen.getByRole("button", {
      name: "Enlarge the photo of Desk lamp",
    });
    await fireEvent.click(button);
    const preview = await screen.findByRole("dialog", {
      name: "Image preview",
    });
    const image = preview.querySelector("img");
    expect(image?.getAttribute("src")).toBe(
      "/api/v1/media/assets/media-1?variant=preview",
    );
    await fireEvent.keyDown(preview, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(button);
  });
});
