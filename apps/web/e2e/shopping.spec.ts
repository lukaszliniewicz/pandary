import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const item = { key: "item", display_name: "Item" };

for (const width of [1280, 390]) {
  test(`shows what to buy and counts what was bought at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 860 });
    const commands: Record<string, unknown>[][] = [];
    const entry = (
      node_id: string,
      title: string,
      quantity: number,
      minimum: number | null,
      to_buy: number | null,
      place: string | null,
    ) => ({
      node_id,
      title,
      kind: item,
      place,
      representative_media_id: null,
      quantity,
      minimum,
      to_buy,
      node_revision: 3,
    });
    const all = [
      entry("batteries", "AA batteries", 2, 8, null, "Hall cupboard"),
      entry("filters", "Coffee filters, size 4", 0, 1, null, "Kitchen"),
      entry("glasses", "Wine glasses", 5, null, 1, null),
      entry("bags", "Bin bags", 40, 10, null, "Under the sink"),
    ];
    await page.route("**/api/v1/**", async (route) => {
      const url = new URL(route.request().url());
      const path = url.pathname.replace("/api/v1", "");
      let body: unknown = [];
      if (path === "/auth/me")
        body = {
          account_id: "019fc000-0000-7000-8000-000000000010",
          workspace_id: "019fc000-0000-7000-8000-000000000011",
          session_id: "019fc000-0000-7000-8000-000000000012",
          device_id: null,
          role: "owner",
          client_kind: "web",
          expires_at: "2027-10-01T00:00:00Z",
          account: {
            id: "019fc000-0000-7000-8000-000000000010",
            email: "owner@example.test",
            display_name: "Test owner",
            must_change_password: false,
          },
          workspace: {
            id: "019fc000-0000-7000-8000-000000000011",
            name: "Home",
            slug: "home",
          },
        };
      if (path === "/health") body = { status: "ok" };
      if (path === "/review")
        body = { proposals: [], affected_record_count: 0, pending_count: 0 };
      if (path === "/catalogue/commands") {
        const sent = route.request().postDataJSON().commands as {
          op: string;
          node: string;
          by: number;
        }[];
        commands.push(sent);
        for (const { op, node, by } of sent)
          if (op === "change_quantity")
            all.find(({ node_id }) => node_id === node)!.quantity += by;
        body = {
          results: sent.map(() => ({ changed: true })),
          nodes: sent.map(({ node }) => ({
            id: node,
            version: 6,
            previous_version: 3,
          })),
        };
      }
      if (path === "/catalogue/stock") {
        const items = all
          .map((entry) => ({
            ...entry,
            buy: Math.max(
              (entry.minimum ?? 0) - entry.quantity,
              entry.to_buy ?? 0,
              0,
            ),
          }))
          .sort((left, right) => Number(right.buy > 0) - Number(left.buy > 0));
        body = {
          items,
          total: items.length,
          total_to_buy: items.filter(({ buy }) => buy > 0).length,
        };
      }
      await route.fulfill({ json: body });
    });

    await page.goto("/shopping");
    const toBuy = page.getByRole("region", { name: "To buy" });
    const enough = page.getByRole("region", { name: "Enough at home" });
    await expect(toBuy.getByRole("listitem")).toHaveCount(3);
    await expect(enough.getByRole("listitem")).toHaveCount(1);
    await page.screenshot({
      path: testInfo.outputPath(`shopping-${width}.png`),
      fullPage: true,
    });
    const { violations } = await new AxeBuilder({ page })
      .include("main")
      .analyze();
    expect(violations).toEqual([]);
    expect(
      await page.evaluate(
        () => window.document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);

    await toBuy.getByRole("button", { name: "AA batteries: bought 6" }).click();
    await expect(enough.getByText("AA batteries")).toBeVisible();
    await page.getByRole("button", { name: "Undo" }).click();
    await expect(toBuy.getByText("AA batteries")).toBeVisible();

    await toBuy
      .getByRole("button", { name: "AA batteries: bought another number" })
      .click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("How many did you get?").fill("12");
    await page.screenshot({
      path: testInfo.outputPath(`bought-${width}.png`),
    });
    await dialog.getByRole("button", { name: "Add" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(enough.getByText("14 left")).toBeVisible();

    expect(commands).toEqual([
      [{ op: "change_quantity", node: "batteries", by: 6 }],
      [
        {
          op: "change_quantity",
          node: "batteries",
          by: -6,
          expected_version: 6,
        },
      ],
      [{ op: "change_quantity", node: "batteries", by: 12 }],
    ]);
  });
}
