// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/svelte";
import { afterEach, expect, it } from "vitest";
import { renderSVG } from "uqr";
import { template } from "../../../../e2e/fixtures/printer";
import PrinterLabelPreview from "./PrinterLabelPreview.svelte";

afterEach(cleanup);
it.each(["label_token", "human_code"] as const)(
  "renders the %s QR as an image with the configured quiet zone",
  (payload) => {
    const revision = template();
    revision.specification.code.payload = payload;
    revision.specification.code.quiet_zone_modules = 5;
    render(PrinterLabelPreview, { media: null, template: revision });
    const image = screen.getByRole("img", {
      name: "Sample label QR code",
    }) as HTMLImageElement;
    const expected = renderSVG(
      payload === "human_code"
        ? "067Q9-P4CS1-="
        : "P1:01HXTDH368FPVB378J12MW0NMJ",
      { ecc: "Q", border: 5, pixelSize: 3 },
    );
    expect(decodeURIComponent(image.src.split(",")[1])).toBe(expected);
  },
);
it("hides QR and optional text for a non-QR template", () => {
  const revision = template();
  revision.specification.code.format = "code128";
  revision.specification.fields = {
    human_code: false,
    code: false,
    name: false,
    kind: false,
    breadcrumb: true,
  };
  render(PrinterLabelPreview, { media: null, template: revision });
  expect(screen.queryByRole("img")).toBeNull();
  expect(screen.queryByText("Vintage glassware")).toBeNull();
  expect(screen.getByText("Home / Garage / Cabinet 2")).toBeTruthy();
});
