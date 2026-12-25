import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

test.setTimeout(45_000);
const secret = "S".repeat(43);
const picture = (colour: string, width: number, height: number) =>
  `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}"><rect width="100%" height="100%" fill="${colour}"/><circle cx="50%" cy="50%" r="22%" fill="#ffffff55"/></svg>`;
const record = {
  title: "Cordless drill, 18 V",
  kind: "Item",
  description:
    "Two batteries, the charger and the original case.\nThe chuck sticks a little when it is cold.",
  book: null,
  photo_count: 2,
  properties: [
    { display_name: "Brand", value_type: "text", text: "Bosch" },
    { display_name: "Condition", value_type: "enum", text: "Good" },
    { display_name: "Purchase date", value_type: "date", text: "2024-05-12" },
    // Two properties of a workspace may carry the same name.
    { display_name: "Brand", value_type: "text", text: "Professional" },
  ],
  expires_at: "2099-12-31T12:00:00Z",
};

async function noSideways(page: Page): Promise<void> {
  expect(
    await page.evaluate(
      () => window.document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
}

for (const width of [1280, 390]) {
  test(`opens a link without an account at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 860 });
    const addresses: string[] = [];
    let works = true;
    let waits = 1;
    page.on("request", (request) => addresses.push(request.url()));
    await page.route("**/api/v1/**", async (route) => {
      const path = new URL(route.request().url()).pathname;
      if (!path.startsWith("/api/v1/shared"))
        return route.fulfill({ status: 401, json: { detail: "Sign in" } });
      expect(route.request().headers()["authorization"]).toBe(
        `Pandary-Share ${secret}`,
      );
      if (!works) return route.fulfill({ status: 404, json: { detail: {} } });
      if (path === "/api/v1/shared") return route.fulfill({ json: record });
      if (path.endsWith("/1") && waits-- > 0)
        return route.fulfill({ status: 503, json: { detail: {} } });
      await route.fulfill({
        contentType: "image/svg+xml",
        body: path.endsWith("/1")
          ? picture("#38618c", 1200, 900)
          : picture("#8c5a38", 900, 1200),
      });
    });
    await page.goto(`/shared#${secret}`);
    await expect(
      page.getByRole("heading", { name: "Cordless drill, 18 V" }),
    ).toBeVisible();
    await expect(page.getByText("12 May 2024")).toBeVisible();
    await expect(page.getByAltText(/photo 1 of 2/)).toBeVisible();
    await expect(page.getByRole("link")).toHaveCount(0);
    await expect(page.locator('meta[name="robots"]')).toHaveAttribute(
      "content",
      /noindex/,
    );
    await page.getByText("This link works until").scrollIntoViewIfNeeded();
    await expect(page.getByAltText(/photo 2 of 2/)).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`shared-${width}.png`),
      fullPage: true,
    });
    const { violations } = await new AxeBuilder({ page }).analyze();
    expect(violations).toEqual([]);
    await noSideways(page);
    expect(addresses.filter((address) => address.includes(secret))).toEqual(
      addresses.filter((address) => address.endsWith(`/shared#${secret}`)),
    );

    works = false;
    await page.reload();
    await expect(
      page.getByRole("heading", { name: "This link no longer works" }),
    ).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`shared-ended-${width}.png`),
    });
  });
}

const recordId = "019fc000-0000-7000-8000-000000000048";
const node = {
  id: recordId,
  parent_id: null,
  kind: {
    id: "kind-item",
    key: "item",
    display_name: "Item",
    icon: null,
    suggests_children: false,
    label_by_default: true,
    usually_portable: true,
    is_structural: false,
  },
  provisional_name: "Cordless drill",
  description: "With two batteries.",
  record_state: "ready",
  version: 4,
  properties: {},
  representative_media_id: null,
  representative_media_source: null,
  crop_derivative_status: null,
  breadcrumb: [],
  direct_child_count: 0,
  observations: [],
  attributes: [],
  taxons: [],
  tags: [],
  field_values: [],
  transcript_history_count: 0,
  transcript_history_truncated: false,
  transcript_history: [],
  labels: [],
  book: null,
  lineage_events: [],
  created_at: "2026-10-10",
  updated_at: "2026-10-10",
  archived_at: null,
};
const property = (
  key: string,
  display_name: string,
  text: string,
  suggested: boolean,
) => ({ key, display_name, value_type: "text", text, suggested });

for (const width of [1280, 390]) {
  test(`makes a link and stops it at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    let links: Record<string, unknown>[] = [];
    let sent: unknown;
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname.replace("/api/v1", "");
      if (path.startsWith("/media/assets/"))
        return route.fulfill({
          contentType: "image/svg+xml",
          body: picture(path.endsWith("1") ? "#38618c" : "#8c5a38", 300, 300),
        });
      if (request.method() === "DELETE") {
        links = [];
        return route.fulfill({ status: 204 });
      }
      let body: unknown = [];
      if (path === "/auth/me")
        body = {
          account_id: "owner",
          workspace_id: "workspace",
          session_id: "session",
          device_id: null,
          role: "owner",
          client_kind: "web",
          expires_at: "2027-10-01T00:00:00Z",
          account: {
            id: "owner",
            email: "owner@example.test",
            display_name: "Test owner",
            must_change_password: false,
          },
          workspace: { id: "workspace", name: "Home", slug: "home" },
        };
      if (path === "/health") body = { status: "ok" };
      if (path === "/review")
        body = { proposals: [], affected_record_count: 0, pending_count: 0 };
      if (path === "/locations/tree" || path.endsWith("/contents"))
        body = { nodes: [] };
      if (path === "/transcription/jobs") body = { items: [] };
      if (path === "/nodes/kinds") body = [node.kind];
      if (path === `/nodes/${recordId}`) body = node;
      if (path === "/share-links") body = { items: links };
      if (path === `/nodes/${recordId}/share-options`)
        body = {
          title: "Cordless drill",
          kind: "Item",
          description:
            "Two batteries, the charger and the original case. The chuck sticks a little when it is cold, and one battery holds about half its charge.",
          book: null,
          photos: [1, 2, 3, 4, 5].map((n) => ({
            id: `photo-${n}`,
            suggested: n === 1,
          })),
          properties: [
            property("brand", "Brand", "Bosch", true),
            property("condition", "Condition", "Good", true),
            property("purchase_price", "Purchase price", "249.99 PLN", false),
            property("identifiers", "Identifiers", "SN 3 601 JH1", false),
          ],
        };
      if (path === `/nodes/${recordId}/share-links`) {
        sent = request.postDataJSON();
        const link = {
          id: "link",
          node_id: recordId,
          title: "Cordless drill",
          created_by: "Test owner",
          created_at: "2026-12-24T09:00:00Z",
          expires_at: "2099-12-31T12:00:00Z",
          description: true,
          book: false,
          photo_count: 1,
          property_count: 2,
          opened_count: 3,
          last_opened_at: "2026-12-26T09:00:00Z",
        };
        links = [link];
        body = { link, url: `http://127.0.0.1/shared#${secret}` };
      }
      await route.fulfill({ json: body });
    });
    await page.goto(`/catalogue/${recordId}`);
    await page.getByRole("button", { name: "Share", exact: true }).click();
    const dialog = page.getByRole("dialog");
    await expect(
      dialog.getByRole("checkbox", { name: /Purchase price/ }),
    ).not.toBeChecked();
    await page.screenshot({
      path: testInfo.outputPath(`dialog-${width}.png`),
      fullPage: true,
    });
    const { violations } = await new AxeBuilder({ page })
      .include("[role=dialog]")
      .analyze();
    expect(violations).toEqual([]);
    await dialog.getByRole("button", { name: "Make link" }).click();
    await expect(dialog.getByLabel("Link")).toHaveValue(/\/shared#S{43}$/);
    expect(sent).toEqual({
      description: true,
      book: false,
      photo_ids: ["photo-1"],
      property_keys: ["brand", "condition"],
      days: 7,
    });
    await page.screenshot({ path: testInfo.outputPath(`link-${width}.png`) });
    await dialog.getByRole("button", { name: "Done" }).click();
    const shared = page.getByRole("region", { name: "Shared" });
    await expect(shared).toContainText("until 31 December 2099");
    await noSideways(page);
    await page.screenshot({ path: testInfo.outputPath(`record-${width}.png`) });
    await shared.getByRole("button", { name: "Stop" }).click();
    await page.getByRole("button", { name: "Stop link" }).click();
    await expect(shared).toHaveCount(0);
  });
}
