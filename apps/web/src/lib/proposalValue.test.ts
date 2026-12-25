import { describe, expect, it } from "vitest";

import { formatProposalValue } from "./proposalValue";

describe("proposal value presentation", () => {
  it("keeps currency, estimate status and source notes visible for monetary proposals", () => {
    const value = {
      amount: "120.00",
      currency: "PLN",
      basis: "estimate",
      notes: "Model estimate from condition, without live market sources.",
    };
    const formatted = formatProposalValue(value);
    expect(formatted.text).toBe("120.00 PLN · Estimate");
    expect(formatted.inspectable).toBe(true);
    expect(formatted.details).toContain(value.notes);
    expect(value.amount).toBe("120.00");
  });
  it("formats exact values without changing the source object", () => {
    const value = { exact: "2023" };

    expect(formatProposalValue(value)).toEqual({
      text: "2023",
      inspectable: false,
      details: null,
    });
    expect(value).toEqual({ exact: "2023" });
  });

  it("formats bounded and open ranges", () => {
    expect(formatProposalValue({ min: 10, max: 20 }).text).toBe("10–20");
    expect(formatProposalValue({ minimum: 10 }).text).toBe("At least 10");
    expect(formatProposalValue({ maximum: 20 }).text).toBe("Up to 20");
  });

  it("formats measurements with their unit", () => {
    expect(formatProposalValue({ value: 12.5, unit: "cm" }).text).toBe(
      "12.5 cm",
    );
    expect(formatProposalValue({ amount: 2, units: "kg" }).text).toBe("2 kg");
  });

  it("formats lists as readable values", () => {
    expect(formatProposalValue(["red", "metal", "small"]).text).toBe(
      "red, metal, small",
    );
    expect(
      formatProposalValue({ values: [{ exact: "red" }, { exact: "blue" }] })
        .text,
    ).toBe("red, blue");
  });

  it("keeps strings readable and offers an explicit fallback inspector", () => {
    expect(formatProposalValue("Unclassified photo").text).toBe(
      "Unclassified photo",
    );
    const value = { exact: { unexpected: "shape" }, source: "model" };
    const formatted = formatProposalValue(value);
    expect(formatted.text).toBe("Structured value");
    expect(formatted.inspectable).toBe(true);
    expect(formatted.details).toContain('"source": "model"');
    expect(value).toEqual({ exact: { unexpected: "shape" }, source: "model" });
  });
});
