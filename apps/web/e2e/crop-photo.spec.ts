import { expect, test } from "@playwright/test";
import type { FocusReviewSlide, NodeDetail } from "../src/lib/api/types";

const session = {
  account_id: "crop-test-account",
  workspace_id: "crop-test-workspace",
  session_id: "crop-test-session",
  device_id: null,
  role: "member",
  client_kind: "web",
  expires_at: "2035-01-01T00:00:00Z",
  account: {
    id: "crop-test-account",
    email: "crop@example.test",
    display_name: "Crop tester",
    must_change_password: false,
  },
  workspace: { id: "crop-test-workspace", name: "Crop test", slug: "crop" },
};

const slide: FocusReviewSlide = {
  slide_id: "node-one:observation-one",
  node_id: "node-one",
  observation_id: "observation-one",
  fifo_at: "2026-10-05T10:00:00Z",
  observed_at: "2026-10-05T10:00:00Z",
  received_at: "2026-10-05T10:00:00Z",
  node_version: 3,
  node_state: "captured",
  node_kind: "item",
  node_title: "Brass desk lamp",
  node_description: null,
  node_description_truncated: false,
  node_properties: {},
  node_properties_truncated: false,
  parent_id: null,
  representative_media_id: "media-one",
  raw_user_text: null,
  raw_user_text_truncated: false,
  barcode_value: null,
  media: [
    {
      media_asset_id: "media-one",
      mime_type: "image/svg+xml",
      byte_size: 180,
      width: 400,
      height: 300,
      role: "original",
      position: 0,
      content_url: "/api/v1/media/assets/media-one",
    },
  ],
  available_media_count: 1,
  available_media_truncated: false,
  processing_run: null,
  decomposition_proposal: null,
  manual_split_allowed: false,
};

const cropped: NodeDetail = {
  id: "node-one",
  parent_id: null,
  kind: {
    id: "kind-item",
    key: "item",
    display_name: "Item",
    icon: null,
    suggests_children: false,
    label_by_default: false,
    usually_portable: true,
    is_structural: false,
  },
  provisional_name: "Brass desk lamp",
  description: null,
  record_state: "captured",
  version: 4,
  properties: {},
  representative_media_id: "media-one",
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
  created_at: "2026-08-12T10:00:00Z",
  updated_at: "2026-08-12T10:00:00Z",
  archived_at: null,
};

for (const width of [1280, 390]) {
  test(`Focus crops the photo on stage at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: width > 600 ? 820 : 760 });
    const crops: Array<Record<string, unknown>> = [];
    const unhandled: string[] = [];
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      let body: unknown;
      if (path === "/api/v1/auth/me") body = session;
      else if (path === "/api/v1/health") body = { status: "ok" };
      else if (path === "/api/v1/identity/workspaces")
        body = [{ ...session.workspace, role: "member", current: true }];
      else if (path === "/api/v1/review")
        body = { proposals: [], affected_record_count: 0 };
      else if (path === "/api/v1/review/captures") body = { captures: [] };
      else if (path === "/api/v1/locations/tree")
        body = { nodes: [], roots: [] };
      else if (path === "/api/v1/review/focus")
        body = { slides: [slide], next_cursor: null };
      else if (path === "/api/v1/nodes/node-one/crop") {
        expect(request.method()).toBe("POST");
        expect(request.headers()["idempotency-key"]).toBeTruthy();
        crops.push(request.postDataJSON() as Record<string, unknown>);
        body = cropped;
      } else if (path === "/api/v1/requests") {
        body = { items: [] };
      } else if (path.startsWith("/api/v1/media/assets/")) {
        return route.fulfill({
          status: 200,
          contentType: "image/svg+xml",
          body: '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300"><rect width="400" height="300" fill="#4f6f85"/><circle cx="200" cy="150" r="80" fill="#d9b45a"/></svg>',
        });
      } else {
        unhandled.push(`${request.method()} ${path}`);
        return route.fulfill({
          status: 501,
          contentType: "application/json",
          body: JSON.stringify({ detail: `Unmocked ${path}` }),
        });
      }
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    });

    await page.goto("/review?queue=captures&focus=1&keep=1");
    await expect(page.locator(".focus-slide-heading")).toContainText(
      "Brass desk lamp",
    );
    await page.locator(".focus-media").hover();
    await page.getByRole("button", { name: "Crop this photo" }).click();

    const dialog = page.getByRole("dialog", { name: "Crop this photo" });
    await expect(dialog).toBeVisible();
    const save = dialog.getByRole("button", { name: "Save crop" });
    await expect(save).toBeDisabled();

    const handle = dialog.getByRole("button", {
      name: "Resize crop from the bottom right edge",
    });
    const box = (await handle.boundingBox())!;
    const surface = (await dialog
      .getByRole("group", { name: "Crop area" })
      .boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(
      box.x + box.width / 2 - surface.width * 0.3,
      box.y + box.height / 2 - surface.height * 0.25,
      { steps: 6 },
    );
    await page.mouse.up();
    await expect(save).toBeEnabled();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(width);
    await page.screenshot({
      path: testInfo.outputPath(`crop-dialog-${width}.png`),
    });

    await save.click();
    await expect(dialog).toHaveCount(0);
    await expect(page.locator(".focus-status")).toContainText("Crop saved");
    expect(crops).toHaveLength(1);
    const request = crops[0] as {
      expected_version: number;
      crop: {
        source_media_id: string;
        coordinate_space: string;
        rect: { x: number; y: number; width: number; height: number };
      };
    };
    expect(request.expected_version).toBe(3);
    expect(request.crop.source_media_id).toBe("media-one");
    expect(request.crop.coordinate_space).toBe("normalized_orientation_v1");
    expect(request.crop.rect.x).toBe(0);
    expect(request.crop.rect.y).toBe(0);
    expect(request.crop.rect.width).toBeGreaterThan(0.55);
    expect(request.crop.rect.width).toBeLessThan(0.85);
    expect(request.crop.rect.height).toBeGreaterThan(0.6);
    expect(request.crop.rect.height).toBeLessThan(0.9);
    expect(unhandled).toEqual([]);
  });
}
