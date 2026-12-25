import { describe, expect, it } from "vitest";
import { labelPrintDocument } from "./labelPrint";

describe("labelPrintDocument", () => {
  it("prints a QR code of the payload beside the escaped name and codes", () => {
    const html = labelPrintDocument({
      title: 'Box <3 & "spares"',
      code: "B-12",
      human_code: "8P7K2-MQ4S1-H",
      payload: "P1:01HXTDH368FPVB378J12MW0NMJ",
    });
    expect(html).toContain("<svg");
    expect(html).toContain("Box &lt;3 &amp; &quot;spares&quot;");
    expect(html).toContain("<h1>B-12</h1>");
    expect(html).toContain('<p class="permanent">8P7K2-MQ4S1-H</p>');
    expect(html).toContain("@page{size:62mm 35mm");
    expect(html).not.toContain("<3 &");
  });

  it("leads with the label code when the record has no code", () => {
    const html = labelPrintDocument({
      title: "Shelf",
      human_code: "8P7K2-MQ4S1-H",
      payload: "P1:01HXTDH368FPVB378J12MW0NMJ",
    });
    expect(html).toContain("<h1>8P7K2-MQ4S1-H</h1>");
    expect(html).not.toContain('class="permanent"');
  });
});
