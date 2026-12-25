import { expect, test } from "@playwright/test";
import type { NodeDetail } from "../src/lib/api/types";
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

const pairingUri = "pandary://pair/?v=1&origin=https%3A%2F%2Fpandary.local";
for (const width of [1280, 390]) {
  test(`Help, settings and cover provenance preserve authority at ${width}px`, async ({
    page,
    context,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    let currentDetail: NodeDetail = {
      ...detail,
      representative_media_id: "crop-1",
      representative_media_source: "automatic",
    };
    const writes: unknown[] = [];
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("**/pandary-pairing.txt", (route) =>
      route.fulfill({ contentType: "text/plain", body: pairingUri }),
    );
    await page.route("**/api/v1/**", async (route) => {
      if (new URL(route.request().url()).pathname.includes("/media/")) {
        await route.fulfill({
          contentType: "image/svg+xml",
          body: '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="900"><rect width="300" height="900" fill="#8ba892"/></svg>',
        });
        return;
      }
      const path = new URL(route.request().url()).pathname;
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
      if (path === "/api/v1/meta")
        body = {
          name: "Pandary",
          descriptor: "A directory for physical things",
          api_version: "v1",
          python_target: "3.14",
        };
      if (path === "/api/v1/ready")
        body = { status: "ready", checks: { database: "ok", migration: "ok" } };
      if (path === "/api/v1/locations/tree") body = { nodes: [], roots: [] };
      if (path.endsWith("/contents")) body = { nodes: [] };
      if (path === "/api/v1/nodes/kinds") body = [detail.kind];
      if (path === "/api/v1/transcription/jobs") body = { items: [] };
      if (path === `/api/v1/nodes/${recordId}`) body = currentDetail;
      if (path === `/api/v1/nodes/${recordId}/representative-media`) {
        const request = route.request().postDataJSON();
        writes.push(request);
        currentDetail = {
          ...currentDetail,
          version: currentDetail.version + 1,
          representative_media_id: request.media_asset_id ?? "portrait",
          representative_media_source:
            request.media_asset_id === null ? "automatic" : "manual",
        };
        body = currentDetail;
      }
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    });
    await page.goto("/help");
    const copy = page.getByRole("button", { name: "Copy pairing URI" });
    await copy.click();
    await expect(page.getByText("Pairing URI copied.")).toBeVisible();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
      pairingUri,
    );
    await expect(
      page.getByRole("link", { name: "Download pairing file" }),
    ).toHaveAttribute("href", "/pandary-pairing.txt");
    const caSection = page.locator("details").filter({
      has: page.getByText("Enroll the local CA deliberately", {
        exact: true,
      }),
    });
    await caSection.locator("summary").focus();
    await page.keyboard.press("Enter");
    await expect(caSection).toHaveAttribute("open", "");
    await expect(
      caSection.getByRole("link", { name: /Download local CA certificate/ }),
    ).toHaveAttribute("href", "/pandary-local-ca.pem");
    await expect(
      caSection.getByRole("link", { name: /Download local CA certificate/ }),
    ).toHaveAttribute("rel", "external");
    await caSection.screenshot({
      path: testInfo.outputPath(`help-ca-${width}.png`),
    });
    await expect(
      page.getByRole("link", { name: /Account → Connect a phone/ }),
    ).toHaveAttribute("href", "/account#connect-phone");
    await page.goto("/settings?tab=Appearance");
    const appearance = page.getByRole("button", {
      name: "Appearance",
      exact: true,
    });
    await expect(appearance).toHaveAttribute("aria-current", "page");
    await page.getByRole("button", { name: "Dark", exact: true }).click();
    await expect(
      page.getByRole("button", { name: "Dark", exact: true }),
    ).toHaveClass(/selected/);
    await page.getByRole("button", { name: "Account", exact: true }).click();
    expect(new URL(page.url()).searchParams.get("tab")).toBe("Account");
    await appearance.focus();
    await page.keyboard.press("Enter");
    await expect(appearance).toHaveAttribute("aria-current", "page");
    expect(new URL(page.url()).searchParams.get("tab")).toBe("Appearance");
    await expect(
      page.getByRole("link", { name: /Open fixture/ }),
    ).toHaveAttribute("href", "/design");
    await page
      .locator(".theme-grid")
      .screenshot({ path: testInfo.outputPath(`settings-theme-${width}.png`) });
    await page.goto(`/catalogue/${recordId}`);
    const photo = page.locator(".hero-media img").first();
    await expect(photo).toHaveAttribute(
      "src",
      "/api/v1/media/assets/portrait?variant=preview",
    );
    await expect(photo.locator("..")).toHaveAttribute(
      "href",
      "/api/v1/media/assets/portrait",
    );
    await photo.click();
    const lightbox = page.getByRole("dialog", { name: "Image preview" });
    await expect(
      lightbox.getByRole("img", {
        name: "Evidence for this record",
        exact: true,
      }),
    ).toHaveAttribute("src", "/api/v1/media/assets/portrait?variant=preview");
    await page.keyboard.press("Escape");
    await expect(lightbox).toHaveCount(0);
    await expect(
      page.getByText("Chosen automatically for this record.", { exact: true }),
    ).toBeVisible();
    await page
      .getByRole("button", { name: "Use original cover", exact: true })
      .click();
    await expect(
      page.getByText(
        "Chosen automatically from the newest original evidence.",
        { exact: true },
      ),
    ).toBeVisible();
    expect(writes[0]).toMatchObject({
      expected_version: 4,
      media_asset_id: null,
    });
    currentDetail = {
      ...currentDetail,
      representative_media_id: "crop-1",
      representative_media_source: "unknown",
    };
    await page.reload();
    await expect(
      page.getByText("The cover’s selection history is unavailable.", {
        exact: true,
      }),
    ).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`cover-unknown-${width}.png`),
      fullPage: true,
    });
    await page
      .getByRole("button", { name: "Use automatic cover", exact: true })
      .click();
    await expect(
      page.getByText(
        "Chosen automatically from the newest original evidence.",
        { exact: true },
      ),
    ).toBeVisible();
    await page
      .getByRole("button", { name: "Evidence · 2", exact: true })
      .click();
    await page.getByRole("button", { name: "Cover", exact: true }).click();
    await page.getByRole("button", { name: "Overview", exact: true }).click();
    await expect(
      page.getByText(
        "Pinned by a user. AI and later uploads cannot replace it.",
        { exact: true },
      ),
    ).toBeVisible();
    expect(writes[2]).toMatchObject({
      expected_version: 6,
      media_asset_id: "portrait",
    });
    await page.screenshot({
      path: testInfo.outputPath(`cover-manual-${width}.png`),
      fullPage: true,
    });
    expect(errors).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
  });
}
