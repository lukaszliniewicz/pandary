import { writeFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";
import type {
  CatalogueResponse,
  CatalogueResult,
  NodeDetail,
} from "../src/lib/api/types";

const recordId = "019fc000-0000-7000-8000-000000000030";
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
const result: CatalogueResult = {
  id: recordId,
  parent_id: null,
  kind,
  title: "Red toolbox",
  description: "A metal toolbox from the garage.",
  record_state: "needs_review",
  version: 1,
  breadcrumb: [{ id: "garage", name: "Garage", kind_key: "room" }],
  representative_media_id: "photo-toolbox",
  matched_media_id: null,
  taxonomy_paths: [
    {
      id: "category-tools",
      stable_key: "tools",
      full_path: ["Equipment", "Tools"],
    },
  ],
  attributes: {
    material: "metal",
    colour: "red",
    volume_capacity: 2,
    resale_value: { amount: "75.00", currency: "PLN", basis: "estimate" },
  },
  attribute_units: { volume_capacity: "L" },
  tags: [],
  bibliographic: {},
  score: 1,
  match_reasons: ["semantic_description", "semantic_photo"],
  created_at: "2026-10-01T00:00:00Z",
  updated_at: "2026-10-01T00:00:00Z",
};
const catalogue: CatalogueResponse = {
  query: null,
  requested_mode: "lexical",
  applied_mode: "lexical",
  semantic_state: "not_requested",
  semantic_model_revision_id: null,
  semantic_detail: null,
  results: [result],
  limit: 48,
  offset: 0,
  has_more: false,
};
const detail: NodeDetail = {
  id: recordId,
  parent_id: null,
  kind,
  provisional_name: result.title,
  description: result.description,
  record_state: "needs_review",
  version: 1,
  properties: {},
  representative_media_id: "photo-toolbox",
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
  created_at: result.created_at,
  updated_at: result.updated_at,
  archived_at: null,
};

for (const width of [1280, 390]) {
  test(`catalogue cards and Home recovery retain ownership at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const searches: URL[] = [];
    let homeFailed = true;
    await page.route("**/api/v1/**", async (route) => {
      const url = new URL(route.request().url());
      const path = url.pathname;
      if (path === "/api/v1/media/assets/photo-toolbox") {
        await route.fulfill({
          contentType: "image/svg+xml",
          body: '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="80"><rect width="120" height="80" fill="#ad302a"/><path d="M35 32h50v32H35zM48 24h24v8H48z" fill="#ece0ce"/></svg>',
        });
        return;
      }
      if (
        path === "/api/v1/catalogue" &&
        url.searchParams.get("limit") === "8" &&
        homeFailed
      ) {
        await route.fulfill({
          status: 503,
          contentType: "application/json",
          body: JSON.stringify({ detail: "Fixture read failure" }),
        });
        return;
      }
      let body: unknown = [];
      if (path === "/api/v1/auth/me")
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
        body = catalogue;
      }
      if (path === "/api/v1/catalogue/image-search")
        body = { ...catalogue, applied_mode: "image", semantic_state: "ready" };
      if (path === "/api/v1/nodes/kinds") body = [kind];
      if (path === "/api/v1/locations/tree") body = { nodes: [] };
      if (path === "/api/v1/collections")
        body = [
          {
            id: "collection-tools",
            display_name: "Field kit",
            normalized_name: "field kit",
            revision: 1,
            archived_at: null,
            member_count: 1,
            created_at: result.created_at,
            updated_at: result.updated_at,
          },
        ];
      if (path === "/api/v1/metadata/categories")
        body = [
          {
            id: "category-tools",
            stable_key: "tools",
            full_path: ["Equipment", "Tools"],
          },
        ];
      if (path === `/api/v1/nodes/${recordId}`) body = detail;
      if (path.endsWith("/contents")) body = { nodes: [] };
      if (path === "/api/v1/transcription/jobs") body = { items: [] };
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    });

    await page.goto("/");
    await expect(page.getByRole("alert")).toHaveText(
      "Could not load your catalogue. Try again.",
    );
    await expect(page.getByText("Your catalogue is empty")).toHaveCount(0);
    homeFailed = false;
    await page.getByRole("button", { name: "Try again" }).click();
    await expect(
      page.getByRole("heading", { name: "Recently touched" }),
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Red toolbox Thing · needs review" }),
    ).toHaveAttribute("href", `/catalogue/${recordId}`);
    await expect(
      page.getByRole("link", { name: "Add a book" }),
    ).toHaveAttribute("href", "/capture?mode=book");

    await page.goto("/catalogue?collection_id=collection-tools");
    await expect(
      page.getByRole("link", { name: "Add a record", exact: true }),
    ).toHaveAttribute("href", "/capture");
    // On a narrow screen the Trash link lives in the navigation drawer.
    if (width < 900)
      await page.getByRole("button", { name: "Open navigation" }).click();
    await expect(
      page.getByRole("link", { name: "Trash", exact: true }),
    ).toHaveAttribute("href", "/catalogue/deleted");
    if (width < 900) await page.keyboard.press("Escape");
    await page.keyboard.press("Tab");
    for (const mode of ["Words", "Meaning"]) {
      await page.getByRole("button", { name: mode, exact: true }).focus();
      const tooltip = page.locator(
        `#search-mode-${mode.toLowerCase()}-description`,
      );
      await expect(tooltip).toHaveCSS("opacity", "1");
      const bounds = await tooltip.boundingBox();
      expect(bounds).not.toBeNull();
      expect(bounds!.x).toBeGreaterThanOrEqual(0);
      expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(width);
    }
    const card = page.locator(".result-card");
    await expect(card).toHaveCount(1);
    await expect(card).toHaveCSS("display", "flex");
    await expect(card.locator(".result-media img")).toBeVisible();
    await expect(card.locator(".result-media img")).toHaveAttribute(
      "src",
      "/api/v1/media/assets/photo-toolbox?variant=thumbnail",
    );
    await expect(card.locator(".location")).toHaveText("Garage");
    await expect(card.locator(".result-facets")).toHaveCSS(
      "display",
      width === 390 ? "none" : "flex",
    );
    await expect(card.locator(".result-facets")).toContainText("2 L");
    await expect(card.locator(".result-facets")).toContainText(
      "75.00 PLN · Estimate",
    );
    await expect(card).toHaveAttribute("href", `/catalogue/${recordId}`);
    await page.getByRole("button", { name: /Filters/ }).click();
    await expect(
      page.getByRole("combobox", { name: "Filter by collection" }),
    ).toHaveValue("collection-tools");
    await page
      .getByRole("combobox", { name: "Filter by collection" })
      .selectOption("");
    await expect
      .poll(() => new URL(page.url()).searchParams.has("collection_id"))
      .toBe(false);
    expect(searches.at(-1)?.searchParams.has("collection_id")).toBe(false);
    await page.getByRole("button", { name: /Filters/ }).click();
    await page.locator(".catalogue-page").screenshot({
      path: testInfo.outputPath(`catalogue-list-${width}.png`),
      animations: "disabled",
    });
    await page.getByRole("button", { name: "Grid view" }).click();
    await expect(card).toHaveCSS("display", "grid");
    await expect(card.locator(".result-media")).toHaveCSS("height", "160px");
    await expect(card.locator(".result-arrow")).toBeHidden();
    await page.locator(".catalogue-page").screenshot({
      path: testInfo.outputPath(`catalogue-grid-${width}.png`),
      animations: "disabled",
    });
    const layout = await page.evaluate(() => ({
      viewport: window.innerWidth,
      scrollWidth: document.documentElement.scrollWidth,
      overflowing: Array.from(document.querySelectorAll<HTMLElement>("body *"))
        .map((element) => {
          const rect = element.getBoundingClientRect();
          const style = getComputedStyle(element);
          return {
            tag: element.tagName,
            class: element.getAttribute("class"),
            left: rect.left,
            right: rect.right,
            width: rect.width,
            opacity: style.opacity,
            position: style.position,
            display: style.display,
          };
        })
        .filter(
          (element) =>
            element.width > 0 && element.right > window.innerWidth + 1,
        )
        .slice(0, 40),
    }));
    const layoutPath = testInfo.outputPath("catalogue-layout.json");
    await writeFile(layoutPath, JSON.stringify(layout, null, 2));
    await testInfo.attach("catalogue-layout", {
      path: layoutPath,
      contentType: "application/json",
    });
    expect(layout.scrollWidth).toBeLessThanOrEqual(layout.viewport);
    const photoInput = page.locator('input[type="file"]');
    await photoInput.setInputFiles({
      name: "toolbox.jpg",
      mimeType: "image/jpeg",
      buffer: Buffer.from("fixture-image"),
    });
    await expect(page.locator(".search-state")).toContainText("toolbox.jpg");
    await expect(photoInput).toHaveValue("");
    await expect(
      page.getByRole("button", { name: "Photo", exact: true }),
    ).toBeEnabled();
    await page.getByRole("textbox", { name: "Search catalogue" }).fill("red");
    await expect
      .poll(() => new URL(page.url()).searchParams.get("q"))
      .toBe("red");
    await expect(
      page.getByRole("button", { name: "Photo", exact: true }),
    ).toBeEnabled();
    await card.click();
    await expect(page).toHaveURL(new RegExp(`/catalogue/${recordId}$`));
    await expect(
      page.getByRole("heading", { name: "Red toolbox", level: 1 }),
    ).toBeVisible();
    expect(errors).toEqual([]);
  });
}
