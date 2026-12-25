import { expect, test } from "@playwright/test";
import type { NodeDetail } from "../src/lib/api/types";

const recordId = "019fc000-0000-7000-8000-000000000050";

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
  description: null,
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

test("leaving a record with unsaved edits asks first", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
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
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });

  await page.goto(`/catalogue/${recordId}`);
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  const name = page.getByLabel("Name", { exact: true });
  await name.fill("Brass desk lamp");
  const question = page.getByRole("alertdialog", {
    name: "Discard unsaved changes?",
  });
  const help = page.getByRole("link", { name: "Help", exact: true });

  // A link inside the app: kept, then let go.
  await help.click();
  await expect(question).toBeVisible();
  await question.getByRole("button", { name: "Keep editing" }).click();
  await expect(question).toBeHidden();
  await expect(page).toHaveURL(new RegExp(`/catalogue/${recordId}$`));
  await expect(name).toHaveValue("Brass desk lamp");

  await help.click();
  await question.getByRole("button", { name: "Discard changes" }).click();
  await expect(page).toHaveURL(/\/help$/);

  // The browser's own history: Forward to Help again is held until answered.
  await page.evaluate(() => history.back());
  await expect(page).toHaveURL(new RegExp(`/catalogue/${recordId}$`));
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  await name.fill("Brass reading lamp");
  await page.evaluate(() => history.forward());
  await expect(question).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`/catalogue/${recordId}$`));
  await question.getByRole("button", { name: "Discard changes" }).click();
  await expect(page).toHaveURL(/\/help$/);

  expect(errors).toEqual([]);
});
