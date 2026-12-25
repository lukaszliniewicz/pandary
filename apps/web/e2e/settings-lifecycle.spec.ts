import { expect, test } from "@playwright/test";
import type {
  CategoryPack,
  CategoryPackChangeEntry,
  ToolConnection,
} from "../src/lib/api/types";
import { expectNoSeriousViolations } from "./accessibilityChecks";

const pack: CategoryPack = {
  key: "household",
  display_name: "Household",
  description: "Everyday household Categories.",
  manifest_revision: "2",
  manifest_digest: "b".repeat(64),
  category_count: 3,
  installation: {
    manifest_revision: "1",
    manifest_digest: "a".repeat(64),
    ledger_revision: 1,
    installed_at: "2026-10-06T12:00:00Z",
    updated_at: "2026-10-06T12:00:00Z",
    last_operation_id: null,
  },
};
const entry = (
  path: string[],
  reason: string | null = null,
  count: number | null = null,
): CategoryPackChangeEntry => ({
  stable_key: path.join("-"),
  display_name: path.at(-1) ?? "",
  category_id: path.join("-"),
  parent_stable_key: null,
  parent_id: null,
  path,
  reason,
  count,
});
const connection = (
  id: string,
  name: string,
  state: string,
): ToolConnection => ({
  id,
  version: 3,
  adapter_type: "google_books",
  display_name: name,
  endpoint: null,
  credential_present: true,
  options: {},
  rate_limits: {},
  cache_policy: {},
  attribution_requirements: null,
  privacy_notes: null,
  lifecycle_state: state,
  health_state: state === "active" ? "healthy" : "unknown",
  last_tested_at: null,
});

for (const width of [1280, 390]) {
  test(`changing what is already set up at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const writes: Array<{ path: string; body: unknown }> = [];
    let removed = false;
    let connections = [
      connection("books", "Google Books", "active"),
      connection("old", "Old key", "retired"),
    ];
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname.replace("/api/v1", "");
      const write = request.method() !== "GET";
      if (write) writes.push({ path, body: request.postDataJSON() });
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
          workspace: { id: "workspace", name: "Workshop", slug: "workshop" },
        };
      if (path === "/health") body = { status: "ok" };
      if (path === "/meta")
        body = {
          name: "Pandary",
          descriptor: "A directory for physical things",
          api_version: "v1",
          python_target: "3.14",
        };
      if (path === "/ready")
        body = { status: "ready", checks: { database: "ok", migration: "ok" } };
      if (path === "/metadata/category-packs")
        body = [removed ? { ...pack, installation: null } : pack];
      if (path === "/metadata/category-packs/household/remove") {
        const dryRun = (request.postDataJSON() as { dry_run: boolean }).dry_run;
        removed = !dryRun;
        body = {
          ...pack,
          plan_digest: "c".repeat(64),
          dry_run: dryRun,
          applied: !dryRun,
          installed: dryRun,
          archived: [entry(["Household", "Lighting"], "unused", 0)],
          kept: [
            entry(["Household"], "active_subcategory", 1),
            entry(["Household", "Cleaning"], "in_use", 4),
          ],
        };
      }
      if (path === "/tools")
        body = {
          tools: ["books.lookup", "web.search", "web.read"].map((name) => ({
            name,
            description: `Bounded ${name}`,
            privacy_class: "public",
            default_timeout_seconds: 30,
            default_result_bytes: 1000,
          })),
        };
      if (path === "/tool-connections/old/restore")
        connections = connections.map((item) =>
          item.id === "old" ? { ...item, lifecycle_state: "draft" } : item,
        );
      if (path === "/tool-connections/books")
        connections = connections.map((item) =>
          item.id === "books" ? { ...item, display_name: "Books" } : item,
        );
      if (path === "/tool-connections") body = connections;
      if (path.startsWith("/tool-connections/"))
        body = connections.find((item) => path.includes(item.id));
      await route.fulfill({ json: body });
    });

    await page.goto("/settings?tab=Categories");
    await page
      .getByRole("button", { name: "Remove Household Category pack" })
      .click();
    const dialog = page.getByRole("dialog", { name: "Remove Household" });
    await expect(dialog.getByText("4 records use it")).toBeVisible();
    await expectNoSeriousViolations(page, "the pack removal dialog");
    await page.screenshot({
      path: testInfo.outputPath(`pack-removal-${width}.png`),
    });
    await dialog.getByRole("button", { name: "Remove pack" }).click();
    await expect(dialog).toBeHidden();
    await expect(
      page.getByRole("button", { name: "Remove Household Category pack" }),
    ).toBeHidden();

    await page.goto("/settings?tab=Tools+%26+sources");
    await page.getByRole("button", { name: "Edit Google Books" }).click();
    const editor = page.getByRole("dialog");
    await editor.getByLabel("Name").fill("Books");
    await expectNoSeriousViolations(page, "the connection editor");
    await page.screenshot({
      path: testInfo.outputPath(`connection-editor-${width}.png`),
    });
    await editor.getByRole("button", { name: "Save" }).click();
    await expect(editor).toBeHidden();
    await expect(page.getByText("Books", { exact: true })).toBeVisible();

    await page.getByText(/Retired connections/).click();
    await page.getByRole("button", { name: "Restore Old key" }).click();
    await expect(
      page.getByRole("button", { name: "Restore Old key" }),
    ).toBeHidden();
    await page.screenshot({
      path: testInfo.outputPath(`connections-${width}.png`),
      fullPage: true,
    });
    expect(writes.map((write) => write.path)).toEqual([
      "/metadata/category-packs/household/remove",
      "/metadata/category-packs/household/remove",
      "/tool-connections/books",
      "/tool-connections/old/restore",
    ]);
    expect(errors).toEqual([]);
  });
}
