import { expect, test, type Page } from "@playwright/test";
import type {
  CatalogueResponse,
  CatalogueResult,
  NodeDetail,
} from "../src/lib/api/types";

const kind = {
  id: "kind-thing",
  key: "thing",
  display_name: "Thing",
  icon: null,
  suggests_children: false,
  label_by_default: false,
  usually_portable: true,
  is_structural: false,
};
const timestamp = "2026-12-01T00:00:00Z";
const total = 120;

function recordId(index: number): string {
  return `019fc000-0000-7000-8000-${String(index).padStart(12, "0")}`;
}

function result(index: number): CatalogueResult {
  return {
    id: recordId(index),
    parent_id: null,
    kind,
    title: `Record ${index}`,
    description: null,
    record_state: "active",
    version: 1,
    breadcrumb: [],
    // Alternate portrait and landscape covers that are larger than the tile.
    representative_media_id: index % 2 ? "photo-portrait" : "photo-landscape",
    matched_media_id: null,
    taxonomy_paths: [],
    attributes: {},
    attribute_units: {},
    tags: [],
    bibliographic: {},
    score: 1,
    match_reasons: [],
    created_at: timestamp,
    updated_at: timestamp,
  };
}

function detail(index: number): NodeDetail {
  return {
    id: recordId(index),
    parent_id: null,
    kind,
    provisional_name: `Record ${index}`,
    description: null,
    record_state: "active",
    version: 1,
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
    labels: [],
    book: null,
    lineage_events: [],
    transcript_history_count: 0,
    transcript_history_truncated: false,
    transcript_history: [],
    created_at: timestamp,
    updated_at: timestamp,
    archived_at: null,
  };
}

function svg(width: number, height: number): string {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}"><rect width="${width}" height="${height}" fill="#3d6b58"/><circle cx="${width / 2}" cy="${height / 2}" r="${Math.min(width, height) / 4}" fill="#f2e7d5"/></svg>`;
}

async function mockApi(page: Page, searches: URL[]): Promise<void> {
  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path === "/api/v1/media/assets/photo-portrait") {
      await route.fulfill({
        contentType: "image/svg+xml",
        body: svg(480, 720),
      });
      return;
    }
    if (path === "/api/v1/media/assets/photo-landscape") {
      await route.fulfill({
        contentType: "image/svg+xml",
        body: svg(720, 480),
      });
      return;
    }
    let body: unknown = [];
    if (path === "/api/v1/auth/me")
      body = {
        account_id: "019fc000-0000-7000-8000-000000000910",
        workspace_id: "019fc000-0000-7000-8000-000000000911",
        session_id: "019fc000-0000-7000-8000-000000000912",
        device_id: null,
        role: "owner",
        client_kind: "web",
        expires_at: "2027-10-01T00:00:00Z",
        account: {
          id: "019fc000-0000-7000-8000-000000000910",
          email: "owner@example.test",
          display_name: "Test owner",
          must_change_password: false,
        },
        workspace: {
          id: "019fc000-0000-7000-8000-000000000911",
          name: "Workshop",
          slug: "workshop",
        },
      };
    if (path === "/api/v1/health") body = { status: "ok" };
    if (path === "/api/v1/meta")
      body = {
        name: "Pandary",
        descriptor: "A directory for physical things",
        api_version: "v1",
        python_target: "3.14",
      };
    if (path === "/api/v1/ready")
      body = { status: "ready", checks: { database: "ok", migration: "ok" } };
    if (path === "/api/v1/review")
      body = { proposals: [], affected_record_count: 0 };
    if (path === "/api/v1/jobs") body = { jobs: [] };
    if (path === "/api/v1/catalogue") {
      searches.push(url);
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const limit = Number(url.searchParams.get("limit") ?? 48);
      const end = Math.min(total, offset + limit);
      const response: CatalogueResponse = {
        query: null,
        requested_mode: "lexical",
        applied_mode: "lexical",
        semantic_state: "not_requested",
        semantic_model_revision_id: null,
        semantic_detail: null,
        results: Array.from({ length: end - offset }, (_, i) =>
          result(offset + i + 1),
        ),
        limit,
        offset,
        has_more: end < total,
      };
      body = response;
    }
    if (path === "/api/v1/nodes/kinds") body = [kind];
    if (path === "/api/v1/locations/tree") body = { nodes: [] };
    if (path === "/api/v1/collections") body = [];
    if (path === "/api/v1/metadata/categories") body = [];
    const match = /^\/api\/v1\/nodes\/(019fc000-0000-7000-8000-(\d{12}))$/.exec(
      path,
    );
    if (match) body = detail(Number(match[2]));
    if (path.endsWith("/contents")) body = { nodes: [] };
    if (path === "/api/v1/transcription/jobs") body = { items: [] };
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });
}

for (const width of [1280, 390]) {
  test(`catalogue thumbnails fill and centre their tiles at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockApi(page, []);
    await page.goto("/catalogue");
    // List view is the default; Grid view is switched on after the first pass.
    for (const view of ["list", "grid"]) {
      if (view === "grid")
        await page.getByRole("button", { name: "Grid view" }).click();
      for (const index of [1, 2]) {
        const card = page.locator(".result-card").nth(index - 1);
        const image = card.locator(".result-media img");
        await expect(image).toBeVisible();
        await expect
          .poll(() => image.evaluate((node: HTMLImageElement) => node.complete))
          .toBe(true);
        const frame = await card.locator(".result-media").boundingBox();
        const box = await image.boundingBox();
        expect(frame).not.toBeNull();
        expect(box).not.toBeNull();
        expect(Math.abs(box!.x - frame!.x)).toBeLessThanOrEqual(1);
        expect(Math.abs(box!.y - frame!.y)).toBeLessThanOrEqual(1);
        expect(Math.abs(box!.width - frame!.width)).toBeLessThanOrEqual(1);
        expect(Math.abs(box!.height - frame!.height)).toBeLessThanOrEqual(1);
      }
    }
  });

  test(`back from a record returns to the same catalogue place at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const searches: URL[] = [];
    await mockApi(page, searches);
    await page.goto("/catalogue");
    const cards = page.locator(".result-card");
    await expect(cards).toHaveCount(48);
    await page.getByRole("button", { name: "Load more" }).click();
    await expect(cards).toHaveCount(96);
    await page.getByRole("button", { name: "Load more" }).click();
    await expect(cards).toHaveCount(total);

    const target = page.getByRole("link", { name: /^Record 90\b/ });
    await target.scrollIntoViewIfNeeded();
    const before = await target.boundingBox();
    expect(before).not.toBeNull();

    // Browser back. A scripted click keeps Playwright from scrolling the card
    // again, so the position measured above is the one being left.
    await target.evaluate((link: HTMLElement) => link.click());
    await expect(
      page.getByRole("heading", { name: "Record 90", exact: true }),
    ).toBeVisible();
    await page.goBack();
    await expect(cards).toHaveCount(total);
    await expect
      .poll(async () => (await target.boundingBox())?.y ?? -1)
      .toBeCloseTo(before!.y, -1);
    await expect(target).toBeInViewport();

    // The record's own back link behaves like browser back.
    await target.evaluate((link: HTMLElement) => link.click());
    await expect(
      page.getByRole("heading", { name: "Record 90", exact: true }),
    ).toBeVisible();
    await page
      .getByRole("navigation", { name: "Breadcrumb" })
      .getByRole("link", { name: "Find", exact: true })
      .click();
    await expect(page).toHaveURL(/\/catalogue(\?|$)/);
    await expect(cards).toHaveCount(total);
    await expect(target).toBeInViewport();

    // Revalidation may re-read the loaded rows, but never drops back to page one.
    await page.waitForTimeout(600);
    await expect(cards).toHaveCount(total);
    expect(errors).toEqual([]);
  });
}

test("opening another record before the returned list has refreshed keeps the place", async ({
  page,
}) => {
  await mockApi(page, []);
  await page.goto("/catalogue");
  const cards = page.locator(".result-card");
  await expect(cards).toHaveCount(48);
  await page.getByRole("button", { name: "Load more" }).click();
  await expect(cards).toHaveCount(96);

  // From here on the list's own refresh never arrives, as on a slow connection.
  await page.route("**/api/v1/catalogue?**", () => undefined);
  for (const name of ["Record 70", "Record 80"]) {
    await page
      .getByRole("link", { name: new RegExp(`^${name}\\b`) })
      .evaluate((link: HTMLElement) => link.click());
    await expect(
      page.getByRole("heading", { name, exact: true }),
    ).toBeVisible();
    await page.goBack();
    await expect(cards).toHaveCount(96);
  }
});

test("photo matches are never restored under a text search", async ({
  page,
}) => {
  await mockApi(page, []);
  await page.goto("/catalogue");
  const cards = page.locator(".result-card");
  await expect(cards).toHaveCount(48);
  const open = async (name: string) => {
    await page
      .getByRole("link", { name: new RegExp(`^${name}\\b`) })
      .evaluate((link: HTMLElement) => link.click());
    await expect(
      page.getByRole("heading", { name, exact: true }),
    ).toBeVisible();
  };
  await open("Record 40");
  await page.goBack();
  await expect(cards).toHaveCount(48);

  // The text search never answers again, so only photo matches could be shown.
  await page.route("**/api/v1/catalogue?**", () => undefined);
  await page.route("**/api/v1/catalogue/image-search", (route) =>
    route.fulfill({
      json: {
        query: null,
        requested_mode: "image",
        applied_mode: "image",
        semantic_state: "ready",
        semantic_model_revision_id: null,
        semantic_detail: null,
        results: [result(5)],
        limit: 100,
        offset: 0,
        has_more: false,
      },
    }),
  );
  await page.locator('input[type="file"]').setInputFiles({
    name: "lamp.png",
    mimeType: "image/png",
    buffer: Buffer.from("photo"),
  });
  await expect(cards).toHaveCount(1);
  await page.getByRole("button", { name: "Things", exact: true }).click();
  await open("Record 5");
  await page.goBack();
  await expect(page.getByLabel("Search catalogue")).toBeVisible();
  await page.waitForTimeout(600);
  await expect(cards).toHaveCount(0);
});
