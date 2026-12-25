import { expect, test } from "@playwright/test";
import type { CropDerivativeStatus, NodeDetail } from "../src/lib/api/types";
const recordId = "019fc000-0000-7000-8000-000000000040";
const detail: NodeDetail = {
  id: recordId,
  parent_id: null,
  kind: {
    id: "kind-book",
    key: "item",
    display_name: "Item",
    icon: null,
    suggests_children: false,
    label_by_default: false,
    usually_portable: true,
    is_structural: false,
  },
  provisional_name: "Original evidence",
  description: null,
  record_state: "ready",
  version: 4,
  properties: {},
  representative_media_id: null,
  representative_media_source: null,
  crop_derivative_status: null,
  breadcrumb: [],
  direct_child_count: 0,
  observations: [
    {
      id: "observation-1",
      kind: "photo",
      raw_user_text: null,
      barcode_value: null,
      captured_at: "2026-10-01",
      received_at: "2026-10-01",
      media: [
        {
          id: "portrait",
          mime_type: "image/svg+xml",
          byte_size: 100,
          width: 300,
          height: 900,
          role: "original",
          position: 0,
          url: "/unused",
        },
        {
          id: "landscape",
          mime_type: "image/svg+xml",
          byte_size: 100,
          width: 900,
          height: 300,
          role: "original",
          position: 1,
          url: "/unused",
        },
      ],
    },
  ],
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
  created_at: "2026-10-01",
  updated_at: "2026-10-01",
  archived_at: null,
};

const pending: CropDerivativeStatus = {
  state: "pending",
  lineage_event_id: "lineage-1",
  source_media_id: "portrait",
  derivative_media_id: null,
  active_representative: false,
  outbox_event_id: "outbox-1",
  outbox_state: "pending",
  attempts: 0,
  retry_generation: 0,
  next_attempt_at: null,
  failure_code: null,
  retryable: false,
};
for (const width of [1280, 390]) {
  test(`Evidence and crop status preserve originals and modal authority at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const methods: string[] = [];
    let reads = 0;
    let finishRefresh: (() => void) | undefined;
    await page.route("**/pandary-pairing.txt", (route) =>
      route.fulfill({ status: 404, body: "" }),
    );
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      methods.push(request.method());
      let body: unknown = [];
      if (path === "/api/v1/auth/me")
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
          workspace: { id: "workspace", name: "Workshop", slug: "workshop" },
        };
      if (path === "/api/v1/health") body = { status: "ok" };
      if (path === "/api/v1/locations/tree") body = { nodes: [], roots: [] };
      if (path.endsWith("/contents")) body = { nodes: [] };
      if (path === "/api/v1/nodes/kinds") body = [detail.kind];
      if (path === "/api/v1/transcription/jobs") body = { items: [] };
      if (path === `/api/v1/nodes/${recordId}`) {
        reads++;
        if (reads > 1)
          await new Promise<void>((resolve) => {
            finishRefresh = resolve;
          });
        body = {
          ...detail,
          crop_derivative_status:
            reads === 1
              ? pending
              : {
                  ...pending,
                  state: "ready",
                  derivative_media_id: "crop",
                  active_representative: false,
                  outbox_state: "completed",
                },
        };
      }
      if (path.startsWith("/api/v1/media/assets/")) {
        const portrait = path.endsWith("portrait");
        return route.fulfill({
          contentType: "image/svg+xml",
          body: `<svg xmlns="http://www.w3.org/2000/svg" width="${portrait ? 300 : 900}" height="${portrait ? 900 : 300}"><rect width="100%" height="100%" fill="${portrait ? "#5a3e89" : "#426d8a"}"/><circle cx="150" cy="150" r="100" fill="#f5c451"/></svg>`,
        });
      }
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    });
    await page.goto(`/catalogue/${recordId}`);
    const status = page.getByRole("status", {
      name: "Crop preparation pending",
    });
    await expect(status).toBeVisible();
    expect(reads).toBe(1);
    await expect(
      status.getByRole("link", { name: "Open Activity" }),
    ).toHaveAttribute("href", "/activity");
    await status.getByRole("button", { name: "Refresh", exact: true }).click();
    await expect(
      status.getByRole("button", { name: "Refreshing" }),
    ).toBeDisabled();
    await expect.poll(() => reads).toBe(2);
    await status.screenshot({
      path: testInfo.outputPath(`crop-pending-${width}.png`),
    });
    finishRefresh!();
    await expect(
      page.getByRole("heading", { name: "The crop is ready to use" }),
    ).toBeVisible();
    const ready = page.getByRole("status", { name: "Cropped image ready" });
    await ready.screenshot({
      path: testInfo.outputPath(`crop-ready-${width}.png`),
    });
    const trigger = page.locator(".hero-image a").nth(0);
    await expect(trigger).toHaveAttribute(
      "href",
      "/api/v1/media/assets/portrait",
    );
    await trigger.click();
    const dialog = page.getByRole("dialog", { name: "Image preview" });
    const close = dialog.getByRole("button", { name: "Close image preview" });
    await expect(close).toBeFocused();
    const image = dialog.locator(".lightbox-stage img");
    await expect
      .poll(() => image.evaluate((el: HTMLImageElement) => el.naturalHeight))
      .toBe(900);
    const stage = dialog.getByRole("group", { name: "Zoomable image" });
    const box = await stage.boundingBox();
    if (!box) throw new Error("Lightbox stage has no bounds");
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.wheel(0, -100);
    await expect(image).toHaveAttribute("style", /scale\(1.2\)/);
    await dialog.getByRole("button", { name: "Fit image" }).click();
    await expect(image).toHaveAttribute("style", /scale\(1\)/);
    // Mobile's auto-sized stage settles after image load and ResizeObserver.
    // Compare both live bounds in one layout read, not a pre-zoom snapshot.
    await expect
      .poll(() =>
        stage.evaluate((element) => {
          const container = element.getBoundingClientRect();
          const fitted = element.querySelector("img")!.getBoundingClientRect();
          return (
            fitted.width > 0 &&
            fitted.height > 0 &&
            fitted.left >= container.left - 1 &&
            fitted.top >= container.top - 1 &&
            fitted.right <= container.right + 1 &&
            fitted.bottom <= container.bottom + 1
          );
        }),
      )
      .toBe(true);
    await dialog.screenshot({
      path: testInfo.outputPath(`lightbox-portrait-${width}.png`),
    });
    await close.focus();
    await page.keyboard.press("Shift+Tab");
    await expect(
      dialog.getByRole("button", { name: "Open image 2 of 2" }),
    ).toBeFocused();
    await page.keyboard.press("ArrowRight");
    // The links keep the original; the lightbox shows the lighter preview.
    await expect(image).toHaveAttribute(
      "src",
      "/api/v1/media/assets/landscape?variant=preview",
    );
    await expect(image).toHaveAttribute("style", /scale\(1\)/);
    await expect
      .poll(() => image.evaluate((el: HTMLImageElement) => el.naturalWidth))
      .toBe(900);
    await dialog.screenshot({
      path: testInfo.outputPath(`lightbox-landscape-${width}.png`),
    });
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
    await expect(trigger).toBeFocused();
    expect(await page.evaluate(() => document.body.style.overflow)).not.toBe(
      "hidden",
    );
    expect(methods.every((method) => method === "GET")).toBe(true);
    expect(errors).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
  });
}
