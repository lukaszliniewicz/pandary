import { expect, test } from "@playwright/test";
import type {
  CategoryPack,
  CategoryPackImportResult,
  CategoryPackPreview,
} from "../src/lib/api/types";

const pack: CategoryPack = {
  key: "household",
  display_name: "Household",
  description: "Everyday household Categories.",
  manifest_revision: "1",
  manifest_digest: "a".repeat(64),
  category_count: 1,
  installation: null,
};
const preview: CategoryPackPreview = {
  ...pack,
  can_import: true,
  installed: false,
  conflicts: [],
  entries: [
    {
      stable_key: "pack-cleaning",
      display_name: "Cleaning",
      category_id: "cleaning",
      parent_stable_key: null,
      parent_id: null,
      path: ["Cleaning"],
      action: "create",
      reason: null,
      remediation: null,
    },
  ],
};
const installation = {
  manifest_revision: "1",
  manifest_digest: pack.manifest_digest,
  ledger_revision: 1,
  installed_at: "2026-10-06T12:00:00Z",
  updated_at: "2026-10-06T12:00:00Z",
  last_operation_id: "",
};

for (const width of [1280, 390]) {
  test(`Category pack lost-response and tree recovery at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const writes: Array<{ body: string | null; identity: string | undefined }> =
      [];
    let committed: CategoryPackImportResult | null = null;
    let categoryReads = 0;
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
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
      if (path === "/api/v1/metadata/categories") {
        if (++categoryReads === 2) {
          await route.fulfill({
            status: 503,
            json: { detail: "Tree temporarily unavailable" },
          });
          return;
        }
        body = committed
          ? [
              {
                id: "cleaning",
                parent_id: null,
                stable_key: "pack-cleaning",
                display_name: "Cleaning",
                full_path: ["Cleaning"],
                revision: 1,
                sort_order: 0,
                archived_at: null,
                origin: "pack",
                governance_state: "governed",
              },
            ]
          : [];
      }
      if (path === "/api/v1/metadata/category-packs")
        body = [{ ...pack, installation: committed?.installation ?? null }];
      if (path.endsWith("/household/preview")) body = preview;
      if (path.endsWith("/household/import")) {
        writes.push({
          body: request.postData(),
          identity: request.headers()["idempotency-key"],
        });
        if (!committed) {
          const operationId = (
            request.postDataJSON() as { operation_id: string }
          ).operation_id;
          committed = {
            ...preview,
            installed: true,
            entries: preview.entries.map((entry) => ({
              ...entry,
              action: "noop",
            })),
            outcome: "imported",
            created_category_ids: ["cleaning"],
            reused_category_ids: [],
            noop_category_ids: [],
            installation: { ...installation, last_operation_id: operationId },
          };
          await route.abort("failed");
          return;
        }
        expect(writes[1]).toEqual(writes[0]);
        body = committed;
      }
      await route.fulfill({ json: body });
    });

    await page.goto("/settings?tab=Categories");
    await page
      .getByRole("button", { name: "Preview Household Category pack" })
      .click();
    await expect(page.getByText("Cleaning", { exact: true })).toBeVisible();
    await page
      .getByRole("button", { name: "Import pack", exact: true })
      .click();
    await page
      .getByRole("button", { name: "Confirm import", exact: true })
      .click();
    await expect(
      page.getByRole("button", { name: "Try import again" }),
    ).toBeVisible();
    await expect(page.getByText(/Could not confirm the import/)).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`lost-response-${width}.png`),
      fullPage: true,
    });
    await page.getByRole("button", { name: "Try import again" }).click();
    await page
      .getByRole("button", { name: "Confirm import", exact: true })
      .click();
    await expect(
      page.getByRole("button", { name: "Refresh Category tree" }),
    ).toBeEnabled();
    await expect(
      page.getByRole("button", { name: "Try import again" }),
    ).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: "Import pack", exact: true }),
    ).toBeDisabled();
    await expect(
      page.getByRole("button", {
        name: "Refresh current Category pack preview",
      }),
    ).toBeDisabled();
    expect(writes).toHaveLength(2);
    expect(writes[1]).toEqual(writes[0]);
    expect(JSON.parse(writes[0].body ?? "{}")).toEqual({
      manifest_revision: "1",
      manifest_digest: pack.manifest_digest,
      operation_id: writes[0].identity,
    });
    await page.screenshot({
      path: testInfo.outputPath(`committed-refresh-${width}.png`),
      fullPage: true,
    });
    await page.getByRole("button", { name: "Refresh Category tree" }).click();
    await expect(
      page
        .getByRole("list", { name: "Category hierarchy" })
        .getByText("Cleaning", { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Refresh Category tree" }),
    ).toHaveCount(0);
    expect(writes).toHaveLength(2);
    expect(categoryReads).toBe(3);
    expect(errors).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
    await page.screenshot({
      path: testInfo.outputPath(`recovered-${width}.png`),
      fullPage: true,
    });
  });
}
