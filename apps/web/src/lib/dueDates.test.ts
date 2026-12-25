import { describe, expect, it } from "vitest";

import {
  addInterval,
  canRecordService,
  dueWhen,
  localToday,
  nextService,
} from "./dueDates";

describe("due dates", () => {
  it("keeps month ends and leap days on real dates", () => {
    expect(addInterval("2026-01-31", 1, "months")).toBe("2026-02-28");
    expect(addInterval("2028-01-31", 1, "months")).toBe("2028-02-29");
    expect(addInterval("2028-02-29", 1, "years")).toBe("2029-02-28");
    expect(addInterval("2026-11-15", 3, "months")).toBe("2027-02-15");
    expect(addInterval("2026-10-20", 2, "weeks")).toBe("2026-11-03");
    expect(addInterval("2026-12-31", 1, "days")).toBe("2027-01-01");
    expect(addInterval("2026-12-31", 1, "fortnights")).toBeNull();
    expect(addInterval("2026-12-31", 0, "days")).toBeNull();
    expect(addInterval("2026-12-31", 10_000, "years")).toBeNull();
    expect(addInterval("2026-12-31", 1e300, "days")).toBeNull();
  });

  it("uses the reader's own calendar day", () => {
    expect(localToday(new Date(2026, 11, 3, 23, 59))).toBe("2026-12-03");
    expect(localToday(new Date(2026, 0, 1, 0, 1))).toBe("2026-01-01");
  });

  const value = (
    key: string,
    value: unknown,
    unit: string | null = null,
    review_state = "accepted",
  ) => ({ key, value, unit, review_state });
  const definitions = [
    { key: "service_interval", value_type: "number" },
    { key: "last_serviced", value_type: "date" },
    { key: "purchase_date", value_type: "date" },
  ];
  const interval = value("service_interval", 6, "months");
  const purchased = value("purchase_date", "2026-01-10");

  it("counts a service from the last one, else from the purchase", () => {
    const next = (...values: Parameters<typeof nextService>[0]) =>
      nextService(values, definitions);
    expect(next()).toBeNull();
    expect(next(interval)).toEqual({ on: null });
    expect(next(interval, purchased)).toEqual({ on: "2026-07-10" });
    expect(
      next(
        interval,
        purchased,
        value("last_serviced", "2026-05-01", null, "edited"),
      ),
    ).toEqual({ on: "2026-11-01" });
    // A suggestion nobody has reviewed is not a service.
    expect(
      next(interval, value("last_serviced", "2026-05-01", null, "proposed")),
    ).toEqual({ on: null });
    expect(
      next(value("service_interval", 6, "fortnights"), purchased),
    ).toBeNull();
  });

  it("leaves out properties that were retired or mean something else here", () => {
    const values = [interval, purchased, value("last_serviced", "2026-05-01")];
    const without = (key: string, change: object) =>
      definitions.map((item) =>
        item.key === key ? { ...item, ...change } : item,
      );
    const retired = without("last_serviced", { retired_at: "2026-12-01" });
    expect(nextService(values, retired)).toEqual({ on: "2026-07-10" });
    expect(canRecordService(retired)).toBe(false);
    expect(canRecordService(definitions)).toBe(true);
    expect(
      nextService(values, without("service_interval", { value_type: "text" })),
    ).toBeNull();
  });

  it("says how far away a date is", () => {
    const from = (on: string) => dueWhen(on, "2026-12-23");
    expect(from("2026-12-23")).toBe("Today");
    expect(from("2026-12-24")).toBe("Tomorrow");
    expect(from("2026-12-22")).toBe("1 day ago");
    expect(from("2027-01-20")).toBe("In 4 weeks");
    expect(from("2027-06-23")).toBe("In 6 months");
    expect(from("2023-12-23")).toBe("3 years ago");
  });
});
