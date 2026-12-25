import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const account = "019fc000-0000-7000-8000-000000000010";
const workspace = "019fc000-0000-7000-8000-000000000011";
const pln = (amount: string, records: number, estimates = 0) => ({
  amounts: [{ currency: "PLN", amount }],
  records,
  estimates,
});
const nothing = { amounts: [], records: 0, estimates: 0 };
const record = (index: number) => ({
  node_id: `thing-${index}`,
  name: `Thing ${index}`,
  kind_key: "item",
  kind_name: "Item",
  code: null,
  place: ["House", index % 2 ? "Study" : "Kitchen"],
  representative_media_id: null,
  brand: null,
  model: null,
  serial_number: null,
  purchase_date: "2024-05-01",
  purchase_price: {
    amount: "100",
    currency: "PLN",
    basis: "user_provided",
    as_of: null,
  },
  resale_value: null,
});

for (const width of [1280, 390]) {
  test(`adds up values and prints the list at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 860 });
    const items = Array.from({ length: 80 }, (_, index) => record(index));
    await page.route("**/api/v1/**", async (route) => {
      const url = new URL(route.request().url());
      const path = url.pathname.replace("/api/v1", "");
      let body: unknown = [];
      if (path === "/auth/me")
        body = {
          account_id: account,
          workspace_id: workspace,
          session_id: "019fc000-0000-7000-8000-000000000012",
          device_id: null,
          role: "owner",
          client_kind: "web",
          expires_at: "2027-10-01T00:00:00Z",
          account: {
            id: account,
            email: "owner@example.test",
            display_name: "Test owner",
            must_change_password: false,
          },
          workspace: { id: workspace, name: "Our home", slug: "home" },
        };
      if (path === "/health") body = { status: "ok" };
      if (path === "/review")
        body = { proposals: [], affected_record_count: 0, pending_count: 0 };
      if (path === "/catalogue/values") {
        const inside = url.searchParams.has("location_id");
        body = {
          columns: [
            { key: "purchase_price", name: "Purchase price" },
            { key: "resale_value", name: "Resale value" },
          ],
          total: {
            records: 80,
            purchase_price: pln("8000", 80),
            resale_value: nothing,
          },
          groups: (inside ? ["Kitchen", "Study"] : ["House"]).map((name) => ({
            kind: "group",
            id: name.toLowerCase(),
            name,
            records: inside ? 40 : 80,
            purchase_price: pln(inside ? "4000" : "8000", inside ? 40 : 80),
            resale_value: nothing,
          })),
          overlapping: false,
          missing: 3,
          suggested: 0,
          place: inside ? [{ id: "house", name: "House" }] : [],
          category: [],
          collection: null,
        };
      }
      if (path === "/catalogue/values/records") {
        const offset = Number(url.searchParams.get("offset"));
        const limit = Number(url.searchParams.get("limit"));
        body = { items: items.slice(offset, offset + limit), total: 80 };
      }
      await route.fulfill({ json: body });
    });

    await page.goto("/values");
    await page.getByRole("link", { name: "House", exact: true }).click();
    await expect(
      page.getByRole("rowheader", { name: /^Kitchen/ }),
    ).toBeVisible();
    await expect(page.getByText("8,000.00 PLN")).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath(`values-${width}.png`) });
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);

    await page.getByRole("link", { name: "List to print" }).click();
    await expect(page.getByRole("row", { name: /^Total/ })).toBeVisible();
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);

    // Paper gets the list alone, and all of it: the app's own frame scrolls inside
    // one screen, which would print the first page only.
    await page.emulateMedia({ media: "print", colorScheme: "dark" });
    await expect(page.locator(".sidebar")).toBeHidden();
    await expect(page.locator(".topbar")).toBeHidden();
    await expect(page.getByRole("link", { name: "Back" })).toBeHidden();
    expect(
      await page.evaluate(() => document.documentElement.scrollHeight),
    ).toBeGreaterThan(2000);
    expect(
      await page
        .getByRole("heading", { name: "Inventory with values" })
        .evaluate((heading) => getComputedStyle(heading).color),
    ).toBe("rgb(0, 0, 0)");
  });
}
