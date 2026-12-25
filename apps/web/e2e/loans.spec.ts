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

for (const width of [1280, 390]) {
  test(`shows who has what and takes a thing back at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 860 });
    const commands: { op: string }[][] = [];
    const entry = (
      node_id: string,
      title: string,
      lent_to: string,
      lent_on: string | null,
      due_back: string | null,
      place: string | null,
    ) => ({
      node_id,
      title,
      kind: item,
      place,
      representative_media_id: null,
      lent_to,
      lent_on,
      due_back,
      node_revision: 3,
    });
    const all = [
      entry("drill", "Cordless drill", "Anna", day(-40), day(-4), "Shed"),
      entry("tent", "Tent for four", "Anna", day(-3), null, null),
      entry("novel", "Solaris", "Tom", day(-90), day(20), "Study, top shelf"),
    ];
    let back: string[] = [];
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
        }[];
        commands.push(sent);
        for (const { op, node } of sent)
          back =
            op === "return"
              ? [...back, node]
              : back.filter((id) => id !== node);
        body = { nodes: sent.map(({ node }) => ({ id: node, version: 6 })) };
      }
      if (path === "/catalogue/loans") {
        const items = all.filter(({ node_id }) => !back.includes(node_id));
        body = { items, total: items.length, borrowers: ["Anna", "Tom"] };
      }
      await route.fulfill({ json: body });
    });

    await page.goto("/loans");
    const anna = page.getByRole("region", { name: "Anna" });
    await expect(anna.getByText("Cordless drill")).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`loans-${width}.png`),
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

    await anna
      .getByRole("button", { name: "Cordless drill: returned" })
      .click();
    await expect(anna.getByText("Cordless drill")).toHaveCount(0);
    await page.getByRole("button", { name: "Undo" }).click();
    await expect(anna.getByText("Cordless drill")).toBeVisible();
    expect(commands).toEqual([
      [{ op: "return", node: "drill", expected_version: 3 }],
      [
        {
          op: "lend",
          node: "drill",
          expected_version: 6,
          lent_to: "Anna",
          lent_on: day(-40),
          due_back: day(-4),
        },
      ],
    ]);
  });
}
