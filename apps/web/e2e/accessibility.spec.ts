import { expect, test, type Page } from "@playwright/test";
import type { NodeDetail } from "../src/lib/api/types";
import {
  expectAccessibleAtEveryWidth,
  expectNoSeriousViolations,
  lostTabStops,
} from "./accessibilityChecks";

const recordId = "019fc000-0000-7000-8000-000000000060";

const detail: NodeDetail = {
  id: recordId,
  parent_id: null,
  kind: {
    id: "kind-thing",
    key: "thing",
    display_name: "Thing",
    icon: null,
    suggests_children: false,
    label_by_default: false,
    usually_portable: true,
    is_structural: false,
  },
  provisional_name: "Brass lamp",
  description: "A small desk lamp with a green shade.",
  record_state: "ready",
  version: 3,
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
  created_at: "2026-10-01",
  updated_at: "2026-10-01",
  archived_at: null,
};

const category = (
  id: string,
  key: string,
  name: string,
  path: string[],
  parent: string | null,
) => ({
  id,
  stable_key: key,
  display_name: name,
  full_path: path,
  parent_id: parent,
  description: null,
  sort_order: 0,
  revision: 1,
  governance_state: "governed",
  archived_at: null,
  created_at: "2026-10-01",
  updated_at: "2026-10-01",
});
const categories = [
  category("cat-tools", "tools", "Tools", ["Tools"], null),
  category(
    "cat-hand",
    "hand-tools",
    "Hand tools",
    ["Tools", "Hand tools"],
    "cat-tools",
  ),
];

async function mockApi(page: Page): Promise<void> {
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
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
    if (path === "/api/v1/locations/tree") body = { nodes: [] };
    if (path === "/api/v1/nodes/kinds") body = [detail.kind];
    if (path.endsWith("/contents")) body = { nodes: [] };
    if (path === "/api/v1/transcription/jobs") body = { items: [] };
    if (path === `/api/v1/nodes/${recordId}`) body = detail;
    if (path === "/api/v1/metadata/categories") body = categories;
    if (path === "/api/v1/identity/workspaces")
      body = [
        {
          id: "019fc000-0000-7000-8000-000000000011",
          name: "Workshop",
          slug: "workshop",
          role: "owner",
          membership_id: "membership-1",
          membership_version: 1,
          current: true,
        },
        {
          id: "019fc000-0000-7000-8000-000000000013",
          name: "Grandmother's house and the long garden shed",
          slug: "grandmothers-house",
          role: "admin",
          membership_id: "membership-2",
          membership_version: 1,
          current: false,
        },
      ];
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });
}

for (const width of [1280, 768, 390]) {
  test(`pages pass axe at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockApi(page);

    await page.goto(`/catalogue/${recordId}`);
    await expect(
      page.getByRole("heading", { name: "Brass lamp" }),
    ).toBeVisible();
    await expectNoSeriousViolations(page, "the record");

    await page.goto("/settings?tab=Categories");
    await expect(
      page.getByRole("list", { name: "Category hierarchy" }),
    ).toBeVisible();
    await expectNoSeriousViolations(page, "category settings");

    await page.goto("/help");
    await expect(page.getByRole("main")).toBeVisible();
    await expectNoSeriousViolations(page, "help");

    if (width < 900) {
      await page.getByRole("button", { name: "Open navigation" }).click();
      await expect(
        page.getByRole("button", { name: "Close navigation" }).first(),
      ).toBeFocused();
      await expectNoSeriousViolations(page, "the open navigation");
      await page.keyboard.press("Escape");
      await expect(
        page.getByRole("button", { name: "Open navigation" }),
      ).toBeFocused();
      // Closed, its links are out of the tab order.
      await expect(
        page.getByRole("navigation", { name: "Primary navigation" }),
      ).toBeHidden();
    }
  });
}

for (const width of [1280, 768, 390]) {
  test(`keyboard stops are findable at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockApi(page);

    await page.goto(`/catalogue/${recordId}`);
    await expect(
      page.getByRole("heading", { name: "Brass lamp" }),
    ).toBeVisible();
    expect(await lostTabStops(page, 45)).toEqual([]);

    await page.goto("/settings?tab=Categories");
    await expect(
      page.getByRole("list", { name: "Category hierarchy" }),
    ).toBeVisible();
    expect(await lostTabStops(page, 45)).toEqual([]);
  });
}

test("capture and the record's edit form are accessible at every width", async ({
  page,
}) => {
  await mockApi(page);
  await page.goto("/capture");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expectAccessibleAtEveryWidth(page, "capture");

  await page.goto(`/catalogue/${recordId}`);
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Save changes", exact: true }),
  ).toBeVisible();
  await expectAccessibleAtEveryWidth(page, "the record's edit form");
});

test("the sidebar fits a short window and its workspace menu fits the sidebar", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 480 });
  await mockApi(page);
  await page.goto("/help");
  const sidebar = page.getByRole("complementary", {
    name: "Primary navigation",
  });
  const trash = sidebar.getByRole("link", { name: "Trash" });
  await expect(trash).toBeInViewport();

  await sidebar.getByLabel(/^Choose workspace/).click();
  const menu = sidebar.locator(".workspace-menu");
  await expect(menu).toBeVisible();
  const [menuBox, sidebarBox] = await Promise.all([
    menu.boundingBox(),
    sidebar.boundingBox(),
  ]);
  expect(menuBox!.x + menuBox!.width).toBeLessThanOrEqual(
    sidebarBox!.x + sidebarBox!.width,
  );
});
