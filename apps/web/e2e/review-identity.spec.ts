import { expect, test } from "@playwright/test";
import type { FocusReviewSlide, NodeDetail } from "../src/lib/api/types";
import { expectAccessibleAtEveryWidth } from "./accessibilityChecks";

const session = {
  account_id: "review-test-account",
  workspace_id: "review-test-workspace",
  session_id: "review-test-session",
  device_id: null,
  role: "member",
  client_kind: "web",
  expires_at: "2035-01-01T00:00:00Z",
  account: {
    id: "review-test-account",
    email: "review@example.test",
    display_name: "Review tester",
    must_change_password: false,
  },
  workspace: {
    id: "review-test-workspace",
    name: "Review test",
    slug: "review-test",
  },
};

function slide(id: string): FocusReviewSlide {
  return {
    slide_id: `node-${id}:observation-${id}`,
    node_id: `node-${id}`,
    observation_id: `observation-${id}`,
    fifo_at: "2026-10-05T10:00:00Z",
    observed_at: "2026-10-05T10:00:00Z",
    received_at: "2026-10-05T10:00:00Z",
    node_version: 1,
    node_state: "captured",
    node_kind: "item",
    node_title: `Capture ${id}`,
    node_description: null,
    node_description_truncated: false,
    node_properties: { colour: "blue" },
    node_properties_truncated: false,
    parent_id: null,
    representative_media_id: `media-${id}`,
    raw_user_text: "Original capture note",
    raw_user_text_truncated: false,
    barcode_value: null,
    media: [
      {
        media_asset_id: `media-${id}`,
        mime_type: "image/svg+xml",
        byte_size: 180,
        width: 400,
        height: 300,
        role: "original",
        position: 0,
        content_url: `/api/v1/media/assets/media-${id}`,
      },
    ],
    available_media_count: 1,
    available_media_truncated: false,
    processing_run: null,
    decomposition_proposal: null,
    manual_split_allowed: false,
  };
}

function nodeDetail(
  id: string,
  overrides: Partial<NodeDetail> = {},
): NodeDetail {
  return {
    id: `node-${id}`,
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
    provisional_name: `Capture ${id}`,
    description: "A bounded current description",
    record_state: "captured",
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
    transcript_history_count: 0,
    transcript_history_truncated: false,
    transcript_history: [],
    labels: [],
    book: null,
    lineage_events: [],
    created_at: "2026-08-12T10:00:00Z",
    updated_at: "2026-08-12T10:00:00Z",
    archived_at: null,
    ...overrides,
  };
}

test("Focus retains per-slide drafts, notes, keyboard traversal, media preview and URL state", async ({
  page,
}, testInfo) => {
  let currentDetail = nodeDetail("one");
  const canonicalWrites: Array<Record<string, unknown>> = [];
  const unhandled: string[] = [];
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    let body: unknown;
    if (path === "/api/v1/auth/me") body = session;
    else if (path === "/api/v1/health") body = { status: "ok" };
    else if (path === "/api/v1/identity/workspaces")
      body = [
        {
          ...session.workspace,
          role: "member",
          membership_id: "review-test-membership",
          membership_version: 1,
          current: true,
        },
      ];
    else if (path === "/api/v1/nodes/node-one") {
      if (request.method() === "PATCH") {
        const payload = request.postDataJSON() as Record<string, unknown>;
        const title =
          canonicalWrites.length === 0
            ? "Reviewed capture one"
            : "Final capture one";
        expect(payload).toEqual({
          operation_id: expect.any(String),
          expected_version: currentDetail.version,
          provisional_name: title,
        });
        canonicalWrites.push(payload);
        currentDetail = {
          ...currentDetail,
          provisional_name: title,
          version: currentDetail.version + 1,
        };
      } else {
        expect(request.method()).toBe("GET");
      }
      body = currentDetail;
    } else if (path === "/api/v1/review")
      body = { proposals: [], affected_record_count: 0 };
    else if (path === "/api/v1/review/captures") body = { captures: [] };
    else if (path === "/api/v1/requests") body = { items: [] };
    else if (path === "/api/v1/locations/tree") body = { nodes: [], roots: [] };
    else if (path === "/api/v1/review/focus") {
      const filter = new URL(route.request().url()).searchParams.get("filter");
      body = {
        slides: [slide("one"), slide("two")].map((item) =>
          filter === "all_editable" ? { ...item, node_state: "ready" } : item,
        ),
        next_cursor: null,
      };
    } else if (path.startsWith("/api/v1/media/assets/")) {
      return route.fulfill({
        status: 200,
        contentType: "image/svg+xml",
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300"><rect width="400" height="300" fill="#4f6f85"/><text x="30" y="150" fill="white">Original evidence</text></svg>',
      });
    } else {
      unhandled.push(`${route.request().method()} ${path}`);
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

  await page.goto("/review?queue=captures&focus=1&keep=1#evidence");
  await expect(page.locator(".focus-slide-heading")).toContainText(
    "Capture one",
  );
  await expectAccessibleAtEveryWidth(page, "Focus review");
  const media = page.locator(".focus-media a").first();
  await expect(media).toHaveAttribute("href", "/api/v1/media/assets/media-one");
  await expect(media).toHaveAttribute("rel", "external");
  await media.click();
  await expect(
    page.getByRole("dialog", { name: "Image preview" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Close image preview" }).click();
  await expect(media).toBeFocused();

  const help = page.locator(".focus-shortcuts");
  const helpToggle = help.locator("summary");
  await helpToggle.click();
  await expect(help).toHaveAttribute("open", "");
  await page.keyboard.press("ArrowRight");
  await expect(page.locator(".focus-slide-heading")).toContainText(
    "Capture one",
  );
  await page.keyboard.press("Escape");
  await expect(help).not.toHaveAttribute("open", "");
  await expect(page.locator(".focus-review")).toBeVisible();
  await helpToggle.click();
  await expect(help).toHaveAttribute("open", "");
  await helpToggle.click();
  await expect(help).not.toHaveAttribute("open", "");

  // Focus fills the window until the reviewer asks for the sidebar back.
  const showSidebar = page.getByRole("button", {
    name: "Show the sidebar",
    exact: true,
  });
  await expect(showSidebar).toHaveAttribute("aria-pressed", "true");
  expect(new URL(page.url()).searchParams.get("focus_viewport")).toBe("1");
  await expect(page.getByLabel("Primary navigation")).toHaveCount(0);
  await showSidebar.click();
  await expect(
    page.getByRole("button", { name: "Use the whole window", exact: true }),
  ).toHaveAttribute("aria-pressed", "false");
  expect(new URL(page.url()).searchParams.has("focus_viewport")).toBe(false);
  await expect(page.getByLabel("Primary navigation")).toBeVisible();

  const note = page.getByRole("textbox", { name: /AI note/ });
  await note.fill("Keep this note with the first capture");
  await page.locator(".focus-counter").click();
  await page.keyboard.press("ArrowRight");
  await expect(page.locator(".focus-slide-heading")).toContainText(
    "Capture two",
  );
  await expect(note).toHaveValue("");
  await note.fill("Second capture note");
  await page.locator(".focus-counter").click();
  await page.keyboard.press("ArrowLeft");
  await expect(page.locator(".focus-slide-heading")).toContainText(
    "Capture one",
  );
  await expect(note).toHaveValue("Keep this note with the first capture");
  const rail = page.getByRole("navigation", { name: "Focus review filmstrip" });
  await expect(rail).toBeInViewport();
  await rail.getByRole("button", { name: "Open Capture two" }).click();
  await expect(note).toHaveValue("Second capture note");
  await expect(
    rail.getByRole("button", { name: "Open Capture two" }),
  ).toHaveAttribute("aria-current", "true");
  await rail.getByRole("button", { name: "Open Capture one" }).click();
  await expect(note).toHaveValue("Keep this note with the first capture");
  await page
    .getByRole("button", { name: "Edit title: Capture one", exact: true })
    .click();
  const title = page.getByRole("textbox", { name: "Title", exact: true });
  await title.fill("Reviewed capture one");
  await rail.getByRole("button", { name: "Open Capture two" }).click();
  await expect(title).toHaveCount(0);
  await rail.getByRole("button", { name: "Open Capture one" }).click();
  await expect(title).toHaveValue("Reviewed capture one");
  await expect(note).toHaveValue("Keep this note with the first capture");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(
    page.getByRole("button", {
      name: "Edit title: Reviewed capture one",
      exact: true,
    }),
  ).toBeFocused();
  await expect(
    page.getByRole("heading", { name: "Reviewed capture one", exact: true }),
  ).toHaveText("Reviewed capture one");
  await page
    .getByRole("button", {
      name: "Edit title: Reviewed capture one",
      exact: true,
    })
    .click();
  await title.fill("Final capture one");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Final capture one", exact: true }),
  ).toHaveText("Final capture one");
  expect(canonicalWrites.map((write) => write.expected_version)).toEqual([
    1, 2,
  ]);
  expect(canonicalWrites[0].operation_id).not.toBe(
    canonicalWrites[1].operation_id,
  );
  await expect(note).toHaveValue("Keep this note with the first capture");

  // Every control sits in one row on a wide screen.
  const leave = page.getByRole("button", { name: "Leave Focus", exact: true });
  const counter = page.locator(".focus-counter");
  const leaveBox = (await leave.boundingBox())!;
  expect((await counter.boundingBox())!.y).toBeLessThan(
    leaveBox.y + leaveBox.height,
  );
  await page.screenshot({
    path: testInfo.outputPath("review-focus-desktop.png"),
    fullPage: true,
  });
  // Narrower bars shorten their labels or wrap; nothing covers Next.
  const next = page.getByRole("button", { name: "Next record", exact: true });
  for (const size of [
    { width: 1024, height: 768 },
    { width: 768, height: 1024 },
  ]) {
    await page.setViewportSize(size);
    await next.click({ trial: true });
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator(".sidebar")).not.toBeInViewport();
  // On a phone, record navigation moves to a second row.
  const narrowLeaveBox = (await leave.boundingBox())!;
  expect((await counter.boundingBox())!.y).toBeGreaterThanOrEqual(
    narrowLeaveBox.y + narrowLeaveBox.height,
  );
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(rail).toHaveCSS("backdrop-filter", "none");
  await expect(note).toBeVisible();
  await note.scrollIntoViewIfNeeded();
  await page.screenshot({
    path: testInfo.outputPath("review-focus-mobile.png"),
    fullPage: false,
    animations: "disabled",
  });

  await page.getByRole("button", { name: "All editable", exact: true }).click();
  await expect(
    page.getByRole("link", { name: "Open record", exact: true }),
  ).toHaveAttribute("href", "/catalogue/node-one");
  await page.getByRole("button", { name: "Leave Focus", exact: true }).click();
  await expect(page.locator(".focus-review")).toHaveCount(0);
  const url = new URL(page.url());
  expect(url.pathname).toBe("/review");
  expect(url.searchParams.get("keep")).toBe("1");
  expect(url.searchParams.get("queue")).toBe("captures");
  expect(url.searchParams.has("focus")).toBe(false);
  expect(url.hash).toBe("#evidence");
  expect(unhandled).toEqual([]);
  expect(errors).toEqual([]);
});
