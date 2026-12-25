import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const day = (offset: number) => {
  const now = new Date();
  return new Date(
    Date.UTC(now.getFullYear(), now.getMonth(), now.getDate() + offset),
  )
    .toISOString()
    .slice(0, 10);
};
const item = { key: "item", display_name: "Item" };
const document = { key: "document", display_name: "Document" };

for (const width of [1280, 390]) {
  test(`lists what is due and records a service at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 860 });
    const commands: unknown[] = [];
    let serviced = false;
    const due = () => [
      ...(serviced
        ? []
        : [
            {
              node_id: "boiler",
              title: "Gas boiler in the utility room",
              kind: item,
              place: "Utility room",
              representative_media_id: null,
              reason: "service",
              due_on: day(-19),
            },
          ]),
      {
        node_id: "extinguisher",
        title: "Fire extinguisher",
        kind: item,
        place: "Hallway cupboard",
        representative_media_id: null,
        reason: "expiry",
        due_on: day(-400),
      },
      {
        node_id: "passport",
        title: "Passport",
        kind: document,
        place: "Desk, second drawer",
        representative_media_id: null,
        reason: "expiry",
        due_on: day(20),
      },
      {
        node_id: "washer",
        title: "Washing machine",
        kind: item,
        place: null,
        representative_media_id: null,
        reason: "warranty",
        due_on: day(43),
      },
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
      if (path === "/catalogue")
        body = {
          results: [
            {
              id: "boiler",
              title: "Gas boiler in the utility room",
              kind: item,
              record_state: "ready",
              representative_media_id: null,
            },
          ],
          has_more: false,
        };
      if (path === "/jobs/summary")
        body = {
          active: 0,
          waiting_external: 0,
          oldest_waiting_external_at: null,
          failed: 0,
          waiting_external_profiles: [],
        };
      if (path === "/review")
        body = { proposals: [], affected_record_count: 0, pending_count: 0 };
      if (path === "/catalogue/commands") {
        commands.push(route.request().postDataJSON().commands);
        serviced = true;
        body = { commands: [] };
      }
      if (path === "/catalogue/due") {
        expect(url.searchParams.get("today")).toBe(day(0));
        const items = due();
        body = {
          items: items.slice(0, Number(url.searchParams.get("limit"))),
          total: items.length,
          overdue: items.filter((entry) => entry.due_on < day(0)).length,
        };
      }
      await route.fulfill({ json: body });
    });

    await page.goto("/");
    await expect(page.getByText("2 overdue")).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath(`home-${width}.png`) });
    await page.getByRole("link", { name: "See what is coming up" }).click();
    await expect(
      page.getByRole("heading", { level: 1, name: "Coming up" }),
    ).toBeVisible();
    const overdue = page.getByRole("region", { name: "Overdue" });
    await expect(overdue.getByText("Gas boiler")).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`due-${width}.png`),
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

    await overdue
      .getByRole("button", {
        name: "Gas boiler in the utility room: serviced today",
      })
      .click();
    await expect(overdue.getByText("Gas boiler")).toHaveCount(0);
    expect(commands).toEqual([
      [
        {
          op: "set_property",
          node: "boiler",
          key: "last_serviced",
          value: day(0),
        },
      ],
    ]);
  });
}
