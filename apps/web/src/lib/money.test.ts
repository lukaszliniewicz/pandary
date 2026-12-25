import { describe, expect, it } from "vitest";
import { formatMoneyValue, isMoneyDefinition, parseMoneyDraft } from "./money";

const value = { amount: "249.99", currency: "PLN", basis: "user_provided" };

describe("record values", () => {
  it("keeps exact decimal strings, currency and estimate status", () => {
    const estimate = {
      ...value,
      amount: "123456789012.1234",
      basis: "estimate",
      as_of: "2026-10-10",
      notes: "Approximate, assuming working condition.",
    };
    expect(parseMoneyDraft(JSON.stringify(estimate))).toEqual(estimate);
    expect(formatMoneyValue(estimate)).toBe(
      "123456789012.1234 PLN · Estimate · 2026-10-10",
    );
    expect(
      parseMoneyDraft(JSON.stringify({ ...value, amount: "0.00" })).amount,
    ).toBe("0.00");
  });

  it.each([
    { amount: -1 },
    { amount: 249.99 },
    { amount: "-1.00" },
    { amount: "1e3" },
    { amount: "01.00" },
    { amount: "0.12345" },
    { amount: "1\n" },
    { currency: "pln" },
    { currency: "" },
    { currency: "PLN\n" },
    { basis: "certain" },
    { basis: ["estimate"] },
    { as_of: "2026-02-31" },
    { as_of: "0000-01-01" },
    { notes: "x".repeat(1001) },
    { unknown: true },
  ])("rejects incomplete or ambiguous monetary data: %j", (change) => {
    expect(() =>
      parseMoneyDraft(JSON.stringify({ ...value, ...change })),
    ).toThrow();
  });

  it("never accepts an estimated historical purchase price", () => {
    expect(() =>
      parseMoneyDraft(JSON.stringify({ ...value, basis: "estimate" }), false),
    ).toThrow();
    expect(
      parseMoneyDraft(JSON.stringify({ ...value, as_of: "2024-02-29" }), false),
    ).toHaveProperty("as_of", "2024-02-29");
  });

  it("preserves ordinary properties and custom definitions", () => {
    expect(formatMoneyValue({ amount: 12, unit: "cm" })).toBeNull();
    expect(isMoneyDefinition("purchase_price", "text", {})).toBe(false);
    expect(
      isMoneyDefinition("custom", "json", {
        type: "object",
        properties: {
          amount: { type: "string" },
          currency: { type: "string" },
        },
        required: ["amount", "currency", "basis"],
      }),
    ).toBe(false);
  });
});
