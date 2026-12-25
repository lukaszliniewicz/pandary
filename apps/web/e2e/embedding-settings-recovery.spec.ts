import { expect, test } from "@playwright/test";
import type {
  EmbeddingModelRevision,
  ModelEndpoint,
} from "../src/lib/api/types";

const endpoint: ModelEndpoint = {
  id: "endpoint-one",
  version: 1,
  connection_id: "provider",
  provider_model_id: "mock-embed",
  display_alias: "Mock embeddings",
  revision: 1,
  api_dialect: "openai_embeddings",
  lifecycle_state: "active",
  context_limit: null,
  output_limit: null,
  pricing: {},
  rate_limits: {},
  reasoning_mapping: {},
  default_parameters: { output_dimensionality: 3, license: "Apache-2.0" },
  capabilities: [
    {
      id: "cap-text",
      key: "embedding.text",
      declared_value: true,
      observed_value: true,
      effective_value: true,
      administrator_override: false,
      test_status: "passed",
      last_verified_at: null,
      test_detail: {},
    },
  ],
  activated_at: null,
  retired_at: null,
  created_at: "2026-10-06T10:00:00Z",
  updated_at: "2026-10-06T10:00:00Z",
};
const initial: EmbeddingModelRevision = {
  id: "projection-r2",
  stable_key: "catalogue-search",
  revision: 2,
  endpoint_id: endpoint.id,
  endpoint_alias: endpoint.display_alias,
  model_identifier: endpoint.provider_model_id,
  modality: "text",
  dimensions: 3,
  normalized: true,
  distance_metric: "cosine",
  license_metadata: {},
  lifecycle_state: "active",
  test_status: "passed",
  test_detail: "Probe passed",
  active_generation: 11,
  build_id: "build-11",
  build_status: "serving",
  build_generation: 11,
  build_progress_known: true,
  expected_nodes: 10,
  completed_nodes: 10,
  failed_nodes: 0,
  build_purged_at: null,
  indexed_nodes: 10,
  indexed_media: 0,
  activated_at: "2026-10-06T10:00:00Z",
  retired_at: null,
  created_at: "2026-10-06T10:00:00Z",
  updated_at: "2026-10-06T10:00:00Z",
};
for (const width of [1280, 390]) {
  test(`Embedding create and completed-build recovery at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.clock.install({ time: new Date("2026-10-06T12:00:00Z") });
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    let rows = [initial];
    let failRead = false;
    let rebuilds = 0;
    let buildingReadSeen = false;
    const writes: Array<{
      path: string;
      body: Record<string, unknown> | null;
    }> = [];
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
      if (path === "/api/v1/models") body = [endpoint];
      if (path === "/api/v1/embedding-models") {
        if (request.method() === "POST") {
          const submitted = request.postDataJSON() as Record<string, unknown>;
          writes.push({ path, body: submitted });
          expect(submitted).toMatchObject({
            stable_key: "catalogue-search",
            revision: 3,
            endpoint_id: endpoint.id,
            dimensions: 3,
          });
          rows = [
            ...rows,
            {
              ...initial,
              id: String(submitted.id),
              revision: 3,
              lifecycle_state: "draft",
              test_status: "untested",
              test_detail: null,
              active_generation: null,
              build_id: null,
              build_status: null,
              build_generation: null,
              expected_nodes: 0,
              completed_nodes: 0,
              indexed_nodes: 0,
              activated_at: null,
            },
          ];
          await route.abort("failed");
          return;
        }
        if (failRead) {
          failRead = false;
          await route.fulfill({
            status: 503,
            json: { detail: "Projection list unavailable" },
          });
          return;
        }
        if (rows.some((row) => row.build_status === "building")) {
          if (buildingReadSeen)
            rows = rows.map((row) =>
              row.id === initial.id
                ? {
                    ...row,
                    build_status: "serving",
                    active_generation: 13,
                    completed_nodes: 10,
                  }
                : row,
            );
          buildingReadSeen = true;
        }
        body = rows;
      }
      if (
        request.method() === "POST" &&
        path.startsWith("/api/v1/embedding-models/")
      ) {
        writes.push({ path, body: null });
        if (path.endsWith("/test")) {
          rows = rows.map((row) =>
            row.revision === 3
              ? { ...row, test_status: "failed", test_detail: "Probe rejected" }
              : row,
          );
          failRead = true;
          body = { success: false, detail: "Probe rejected" };
        } else if (path.endsWith("/rebuild")) {
          rebuilds += 1;
          if (rebuilds === 1) {
            rows = rows.map((row) =>
              row.id === initial.id
                ? {
                    ...row,
                    active_generation: 12,
                    build_generation: 12,
                    build_id: "build-12",
                  }
                : row,
            );
            await route.abort("failed");
            return;
          }
          rows = rows.map((row) =>
            row.id === initial.id
              ? {
                  ...row,
                  build_status: "building",
                  build_generation: 13,
                  build_id: "build-13",
                  completed_nodes: 8,
                }
              : row,
          );
          buildingReadSeen = false;
          body = {
            scheduled: 10,
            generation: 13,
            build_id: "build-13",
            status: "building",
          };
        } else throw new Error(`Unexpected embedding mutation: ${path}`);
      }
      await route.fulfill({ json: body });
    });
    await page.goto("/settings?tab=Search");
    const add = page.getByRole("button", {
      name: "Add projection",
      exact: true,
    });
    await expect(add).toBeEnabled();
    await expect(add).toHaveAttribute("title", "Add a search projection");
    await expect(add).toHaveText("");
    await add.click();
    const dialog = page.getByRole("dialog");
    const key = dialog.getByLabel("Stable projection key");
    const save = dialog.getByRole("button", {
      name: "Save projection",
      exact: true,
    });
    const close = dialog.getByRole("button", { name: "Close", exact: true });
    await expect(key).toBeFocused();
    await close.focus();
    await close.press("Shift+Tab");
    await expect(save).toBeFocused();
    await save.press("Tab");
    await expect(close).toBeFocused();
    await key.fill("temporary-draft");
    await dialog.press("Escape");
    await expect(add).toBeFocused();
    await add.click();
    await expect(key).toHaveValue("catalogue-search");
    await expect(dialog.getByLabel("Vector dimensions")).toHaveValue("3");
    await save.click();
    await expect(
      dialog.getByText("Could not confirm the search model operation.", {
        exact: false,
      }),
    ).toBeVisible();
    await expect(save).toBeDisabled();
    await expect(close).toBeEnabled();
    await dialog
      .getByRole("button", { name: "Refresh projections", exact: true })
      .click();
    await expect(save).toBeDisabled();
    expect(writes).toHaveLength(1);
    await page.screenshot({
      path: testInfo.outputPath(`create-review-${width}.png`),
      fullPage: true,
    });
    await dialog
      .getByRole("button", { name: "Close and review projections" })
      .click();
    await expect(
      page.getByText(
        "Current projections and generations do not confirm the earlier request.",
        { exact: false },
      ),
    ).toBeVisible();
    await page
      .getByRole("button", { name: "Finish projection review" })
      .click();
    const draftRow = page
      .locator(".projection-row")
      .filter({ has: page.getByText("r3", { exact: true }) });
    await draftRow.getByRole("button", { name: "Run new probe" }).click();
    await expect(
      page.getByText(
        "The probe failed, but the projection list could not be refreshed.",
        { exact: false },
      ),
    ).toBeVisible();
    await expect(add).toBeDisabled();
    expect(writes).toHaveLength(2);
    await page.getByRole("button", { name: "Dismiss", exact: true }).click();
    await page.screenshot({
      path: testInfo.outputPath(`probe-refresh-${width}.png`),
      fullPage: true,
    });
    await page
      .getByRole("button", { name: "Refresh projections", exact: true })
      .click();
    await expect(add).toBeEnabled();
    expect(writes).toHaveLength(2);
    const activeRow = page
      .locator(".projection-row")
      .filter({ has: page.getByText("r2", { exact: true }) });
    await activeRow
      .getByRole("button", { name: "Rebuild", exact: true })
      .click();
    await expect(
      page.getByText("Could not confirm the search model operation.", {
        exact: false,
      }),
    ).toBeVisible();
    await expect(add).toBeDisabled();
    await page
      .getByRole("button", { name: "Refresh projections", exact: true })
      .click();
    await expect(
      activeRow.getByText("Serving generation 12", { exact: true }),
    ).toBeVisible();
    await expect(
      activeRow.getByRole("button", { name: "Rebuild", exact: true }),
    ).toBeDisabled();
    expect(rebuilds).toBe(1);
    await page.screenshot({
      path: testInfo.outputPath(`completed-build-review-${width}.png`),
      fullPage: true,
    });
    await page
      .getByRole("button", { name: "Finish projection review" })
      .click();
    await activeRow.getByRole("button", { name: "Start new rebuild" }).click();
    await expect(
      activeRow.getByText("Building generation 13", { exact: true }),
    ).toBeVisible();
    await expect(
      activeRow.getByRole("button", { name: "Rebuild running" }),
    ).toBeDisabled();
    await page.clock.runFor(3100);
    await expect(
      activeRow.getByText("Serving generation 13", { exact: true }),
    ).toBeVisible();
    await expect(add).toBeEnabled();
    if (width === 390) {
      const copy = activeRow.locator(".row-copy");
      const bounds = await copy.boundingBox();
      expect(bounds?.width).toBeGreaterThanOrEqual(220);
      expect(
        await copy
          .locator(".build-state > small")
          .evaluate((element) => getComputedStyle(element).whiteSpace),
      ).toBe("normal");
    }
    expect(writes).toHaveLength(4);
    expect(rebuilds).toBe(2);
    await page.getByRole("button", { name: "Dismiss", exact: true }).click();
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
