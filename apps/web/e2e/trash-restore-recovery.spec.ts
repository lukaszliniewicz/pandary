import { expect, test } from "@playwright/test";
import type { NodeDetail } from "../src/lib/api/types";
import type { DeletedItem } from "../src/lib/trash";

const nodeId = "019fc000-0000-7000-8000-000000000020";
const item: DeletedItem = {
  node_id: nodeId,
  display_name: "Red toolbox",
  version: 2,
  deleted_at: "2026-10-05T10:00:00Z",
  purge_after: "2026-10-08T10:00:00Z",
};
const receipt = (version: number) => ({
  tombstone_id: `tombstone-${version}`,
  node_id: nodeId,
  state: "restored",
  deleted_at: item.deleted_at,
  deletion_version: version,
  purge_after: item.purge_after,
  restored_at: "2026-10-06T12:00:00Z",
  restoration_version: version + 1,
});
const detail: NodeDetail = {
  id: nodeId,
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
  provisional_name: item.display_name,
  description: "Restored from Trash",
  record_state: "needs_review",
  version: 5,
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
  created_at: item.deleted_at,
  updated_at: "2026-10-06T12:00:00Z",
  archived_at: null,
};
for (const width of [1280, 390]) {
  test(`Trash preserves restore identity and later deletion at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.clock.install({ time: new Date("2026-10-06T12:00:00Z") });
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    let rows = [item];
    let failRead = false;
    const writes: Array<{ version: string | null; key: string }> = [];
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const path = url.pathname;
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
      if (path === "/api/v1/trash/settings")
        body = { auto_empty: false, grace_days: 30 };
      if (path === "/api/v1/trash/erasures/current") body = null;
      if (path === "/api/v1/ready")
        body = { status: "ready", checks: { database: "ok", migration: "ok" } };
      if (path === "/api/v1/nodes/deleted") {
        if (failRead) {
          failRead = false;
          await route.fulfill({
            status: 503,
            json: { detail: "Trash list unavailable" },
          });
          return;
        }
        body = { items: rows, total: rows.length, next_cursor: null };
      }
      if (path === `/api/v1/nodes/${nodeId}/restore-deleted`) {
        expect(request.method()).toBe("POST");
        writes.push({
          version: url.searchParams.get("expected_version"),
          key: request.headers()["idempotency-key"],
        });
        expect(writes.at(-1)?.key).toMatch(/^[\da-f-]{36}$/);
        if (writes.length === 1) {
          rows = [];
          await route.abort("failed");
          return;
        }
        if (writes.length === 2) {
          expect(writes[1]).toEqual(writes[0]);
          rows = [{ ...item, version: 4 }];
          body = receipt(2);
        } else if (writes.length === 3) {
          expect(writes[2].version).toBe("4");
          expect(writes[2].key).not.toBe(writes[0].key);
          rows = [];
          failRead = true;
          body = receipt(4);
        } else throw new Error("Unexpected duplicate restore request");
      }
      if (
        path === "/api/v1/locations/tree" ||
        path === `/api/v1/nodes/${nodeId}/contents`
      )
        body = { nodes: [] };
      if (path === "/api/v1/transcription/jobs") body = { items: [] };
      if (path === `/api/v1/nodes/${nodeId}`) body = detail;
      await route.fulfill({ json: body });
    });
    await page.goto("/catalogue/deleted");
    await expect(
      page.getByRole("heading", { name: "Trash", exact: true }),
    ).toBeVisible();
    await expect(
      page
        .getByRole("navigation", { name: "Breadcrumb" })
        .getByRole("link", { name: "Find", exact: true }),
    ).toHaveAttribute("href", "/catalogue");
    await page.getByRole("button", { name: "Restore", exact: true }).click();
    const retry = page.getByRole("button", {
      name: "Retry same restore",
      exact: true,
    });
    await expect(retry).toBeEnabled();
    await page
      .getByRole("button", { name: "Refresh Trash", exact: true })
      .click();
    await expect(
      page.getByRole("heading", { name: "No deleted items", exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Finish restore review", exact: true }),
    ).toBeDisabled();
    await expect(
      page.getByText(
        "A missing Trash row does not confirm the earlier restore of Red toolbox.",
        { exact: false },
      ),
    ).toBeVisible();
    expect(writes).toHaveLength(1);
    await expect(page).toHaveURL(/\/catalogue\/deleted$/);
    await page.screenshot({
      path: testInfo.outputPath(`uncertain-${width}.png`),
      fullPage: true,
    });
    await retry.click();
    await expect(
      page.getByText(
        "The earlier restore is confirmed, but this item is in Trash again.",
        { exact: false },
      ),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Restore", exact: true }),
    ).toBeDisabled();
    expect(writes).toHaveLength(2);
    await expect(page).toHaveURL(/\/catalogue\/deleted$/);
    await page.getByRole("button", { name: "Dismiss", exact: true }).click();
    await page.screenshot({
      path: testInfo.outputPath(`later-deletion-${width}.png`),
      fullPage: true,
    });
    await page
      .getByRole("button", { name: "Finish restore review", exact: true })
      .click();
    await page.getByRole("button", { name: "Restore", exact: true }).click();
    await expect(
      page.getByText(
        "The item was restored, but Trash could not be refreshed.",
        { exact: false },
      ),
    ).toBeVisible();
    await expect(
      page.getByText("Trash list unavailable", { exact: true }),
    ).toBeVisible();
    await expect(retry).toHaveCount(0);
    expect(writes).toHaveLength(3);
    await page.getByRole("button", { name: "Dismiss", exact: true }).click();
    await page.screenshot({
      path: testInfo.outputPath(`confirmed-refresh-${width}.png`),
      fullPage: true,
    });
    await page
      .getByRole("button", { name: "Refresh Trash", exact: true })
      .click();
    await expect(page).toHaveURL(new RegExp(`/catalogue/${nodeId}$`));
    await expect(
      page.getByRole("heading", { name: "Red toolbox", exact: true }),
    ).toBeVisible();
    expect(writes).toHaveLength(3);
    await expect(page.locator(".toast.danger")).toHaveCount(0);
    expect(errors).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
    await page.screenshot({
      path: testInfo.outputPath(`restored-${width}.png`),
      fullPage: true,
    });
  });
}
