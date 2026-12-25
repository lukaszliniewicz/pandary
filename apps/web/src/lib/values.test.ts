import { describe, expect, it } from "vitest";
import type { RecordValue, ValuedRecord } from "$lib/api/types";
import {
  compareAmounts,
  formatAmount,
  groupingOf,
  sumOf,
  typedAmount,
  valueScope,
  valuesCsvUrl,
  valuesPath,
} from "./values";

describe("amounts", () => {
  it("shows an exact amount without rounding it", () => {
    expect(formatAmount("1234567.5")).toBe("1,234,567.50");
    expect(formatAmount("1000000000005.2999")).toBe("1,000,000,000,005.2999");
    expect(formatAmount("0.0500")).toBe("0.05");
    expect(formatAmount("12.00")).toBe("12.00");
    expect(formatAmount("999")).toBe("999.00");
  });

  it("reads what people type and refuses what could mean two amounts", () => {
    expect(typedAmount(" 1 200,50 ")).toBe("1200.50");
    expect(typedAmount("1\u00a0200")).toBe("1200");
    expect(typedAmount("007.5")).toBe("7.5");
    expect(typedAmount("0")).toBe("0");
    for (const text of ["1.200", "1,200", "1.200,50", "12 zł", "-5", "", ".5"])
      expect(typedAmount(text), text).toBeNull();
  });

  it("adds up a place exactly and per currency", () => {
    const record = (amount: string, currency: string, basis = "evidence") =>
      ({
        purchase_price: { amount, currency, basis, as_of: null } as RecordValue,
        resale_value: null,
      }) as ValuedRecord;
    const records = [
      record("0.1", "PLN"),
      record("0.2", "PLN", "estimate"),
      record("999999999999.9999", "PLN"),
      record("3", "EUR"),
    ];
    const total = {
      amounts: ["PLN", "EUR"].map((currency) => ({ currency, amount: "1" })),
      records: 1,
      estimates: 0,
    };
    expect(sumOf(records.toReversed(), "purchase_price", total)).toEqual({
      amounts: [
        { currency: "PLN", amount: "1000000000000.2999" },
        { currency: "EUR", amount: "3" },
      ],
      records: 4,
      estimates: 1,
    });
    expect(sumOf(records, "resale_value", total).amounts).toEqual([]);
  });

  it("puts the largest first, and those in another currency last", () => {
    const sum = (currency: string, amount: string) => ({
      amounts: [{ currency, amount }],
      records: 1,
      estimates: 0,
    });
    const rows = [sum("PLN", "9"), sum("EUR", "500"), sum("PLN", "10")];
    expect(
      rows
        .sort((left, right) => compareAmounts(left, right, "PLN"))
        .map((row) => row.amounts[0].amount),
    ).toEqual(["10", "9", "500"]);
  });
});

describe("addresses", () => {
  it("keeps the place, category and collection, and nothing else", () => {
    const params = new URLSearchParams(
      "q=lamp&location_id=a&category_id=&collection_id=c&by=category",
    );
    const scope = valueScope(params);
    expect(scope.toString()).toBe("location_id=a&collection_id=c");
    expect(groupingOf(params)).toBe("category");
    expect(groupingOf(new URLSearchParams("by=colour"))).toBe("place");
    expect(valuesPath("/values", scope, { by: "place", rest: "" })).toBe(
      "/values?location_id=a&collection_id=c",
    );
    expect(valuesPath("/values", new URLSearchParams(), { by: "place" })).toBe(
      "/values",
    );
    expect(valuesCsvUrl(scope)).toBe(
      "/api/v1/export/records.csv?location_id=a&collection_id=c&valued=true",
    );
  });
});
