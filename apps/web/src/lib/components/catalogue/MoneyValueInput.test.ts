// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { afterEach, describe, expect, it } from "vitest";
import MoneyValueInput from "./MoneyValueInput.svelte";

afterEach(cleanup);

const price = (extra: Record<string, string> = {}) =>
  JSON.stringify({
    amount: "249.99",
    currency: "PLN",
    basis: "user_provided",
    ...extra,
  });

describe("MoneyValueInput", () => {
  it("offers a value date by default", () => {
    render(MoneyValueInput, { label: "Resale value", value: price() });
    expect(screen.getByLabelText("Resale value value date")).toBeTruthy();
  });

  it("leaves the purchase date to its own property", () => {
    render(MoneyValueInput, {
      label: "Purchase price",
      value: price(),
      offerDate: false,
    });
    expect(screen.queryByLabelText("Purchase price value date")).toBeNull();
    expect(screen.getByLabelText("Purchase price amount")).toBeTruthy();
  });

  it("keeps a stored date editable, even while it is cleared", async () => {
    render(MoneyValueInput, {
      label: "Purchase price",
      value: price({ as_of: "2019-05-01" }),
      offerDate: false,
    });
    const date = screen.getByLabelText("Purchase price value date");
    expect((date as HTMLInputElement).value).toBe("2019-05-01");
    await fireEvent.input(date, { target: { value: "" } });
    expect(screen.getByLabelText("Purchase price value date")).toBeTruthy();
  });
});
