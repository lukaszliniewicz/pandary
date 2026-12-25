import { expect, test } from "@playwright/test";
import type {
  EmbeddingModelRevision,
  ToolConnection,
  ToolPolicy,
} from "../src/lib/api/types";

const catalogue = {
  tools: ["books.lookup", "web.search", "web.read"].map((name) => ({
    name,
    description: `Bounded ${name}`,
    privacy_class: "public",
    default_timeout_seconds: 30,
    default_result_bytes: 1000,
  })),
};
const buildingProjection: EmbeddingModelRevision = {
  id: "revision-1",
  stable_key: "catalogue-search",
  revision: 2,
  endpoint_id: "endpoint-1",
  endpoint_alias: "Qwen embeddings",
  model_identifier: "qwen3-embedding-8b",
  modality: "multimodal",
  dimensions: 4096,
  normalized: true,
  distance_metric: "cosine",
  license_metadata: {},
  lifecycle_state: "active",
  test_status: "passed",
  test_detail: "Probe passed",
  active_generation: 11,
  build_id: "build-12",
  build_status: "building",
  build_generation: 12,
  build_progress_known: true,
  expected_nodes: 10,
  completed_nodes: 8,
  failed_nodes: 0,
  build_purged_at: null,
  indexed_nodes: 10,
  indexed_media: 7,
  activated_at: "2026-08-08T12:00:00Z",
  retired_at: null,
  created_at: "2026-08-08T11:00:00Z",
  updated_at: "2026-08-08T12:05:00Z",
};
for (const width of [1280, 390]) {
  test(`Tool creation recovery and modal lifetime at ${width}px`, async ({
    page,
  }, testInfo) => {
    const initialTime = new Date("2026-10-06T12:00:00Z");
    await page.clock.install({ time: initialTime });
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const connections: ToolConnection[] = [];
    const policies: ToolPolicy[] = [];
    const writes: Array<{ path: string; body: Record<string, unknown> }> = [];
    let failRefresh = false;
    let embeddingReads = 0;
    let releasePoll!: () => void;
    const heldPoll = new Promise<void>((resolve) => {
      releasePoll = resolve;
    });
    let pollFinished!: () => void;
    const finishedPoll = new Promise<void>((resolve) => {
      pollFinished = resolve;
    });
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
      if (path === "/api/v1/embedding-models") {
        embeddingReads += 1;
        if (embeddingReads === 2) {
          await heldPoll;
          await route.fulfill({ json: [buildingProjection] });
          pollFinished();
          return;
        }
        body = [buildingProjection];
      }
      if (path === "/api/v1/tools") body = catalogue;
      if (path === "/api/v1/tool-connections") {
        if (request.method() === "POST") {
          const submitted = request.postDataJSON() as Record<string, unknown>;
          writes.push({ path, body: submitted });
          connections.push({
            id: String(submitted.id),
            adapter_type: String(submitted.adapter_type),
            display_name: String(submitted.display_name),
            endpoint: null,
            credential_present: true,
            options: {},
            rate_limits: {},
            cache_policy: {},
            attribution_requirements: null,
            privacy_notes: null,
            lifecycle_state: "draft",
            health_state: "unknown",
            last_tested_at: null,
          });
          await route.abort("failed");
          return;
        }
        if (failRefresh) {
          failRefresh = false;
          await route.fulfill({
            status: 503,
            json: { detail: "Settings read unavailable" },
          });
          return;
        }
        body = connections;
      }
      if (path === "/api/v1/tool-policies") {
        if (request.method() === "POST") {
          const submitted = request.postDataJSON() as Record<string, unknown>;
          writes.push({ path, body: submitted });
          const policy: ToolPolicy = {
            id: `policy-${policies.length + 1}`,
            stable_key: String(submitted.stable_key),
            revision: policies.length + 1,
            display_name: String(submitted.display_name),
            maximum_calls: 5,
            maximum_wall_time_ms: 30_000,
            maximum_input_bytes: 64_000,
            maximum_output_bytes: 512_000,
            maximum_estimated_cost: null,
            permitted_domains: [],
            privacy_rules: {},
            lifecycle_state: "draft",
            activated_at: null,
            grants: catalogue.tools.map((tool) => ({
              tool: {
                stable_name: tool.name,
                description: tool.description,
                privacy_class: "public",
              },
              tool_connection_id:
                tool.name === "books.lookup" ? null : connections[0].id,
              execution_mode: "automatic",
            })),
          };
          policies.push(policy);
          if (policies.length === 1) {
            await route.abort("failed");
            return;
          }
          failRefresh = true;
          await route.fulfill({ status: 201, json: policy });
          return;
        }
        body = policies;
      }
      await route.fulfill({ json: body });
    });
    await page.goto("/settings?tab=Tools%20%26%20sources");
    await page.getByRole("button", { name: "Add source" }).click();
    await page.getByLabel("Adapter").selectOption("jina_search_reader");
    await page.getByLabel(/API key/).fill("fixture-only-key");
    const close = page.getByRole("button", { name: "Close", exact: true });
    const save = page.getByRole("button", { name: "Save connection" });
    await close.focus();
    await close.press("Shift+Tab");
    await expect(save).toBeFocused();
    await save.press("Tab");
    await expect(close).toBeFocused();
    await page.screenshot({
      path: testInfo.outputPath(`connection-form-${width}.png`),
      fullPage: true,
    });
    await save.click();
    await expect(
      page.getByText(/Could not confirm the connection/),
    ).toBeVisible();
    await expect(save).toBeDisabled();
    expect(writes).toHaveLength(1);
    expect(writes[0].body.credentials).toEqual({ api_key: "fixture-only-key" });
    await page.getByRole("button", { name: "Refresh settings" }).click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    expect(writes).toHaveLength(1);
    await page.getByRole("button", { name: "Add source" }).click();
    await expect(page.getByLabel(/API key/)).toHaveValue("");
    await page.getByRole("dialog").press("Escape");
    await expect(
      page.getByRole("button", { name: "Add source" }),
    ).toBeFocused();

    await page.getByRole("button", { name: "New policy" }).click();
    await page
      .getByRole("button", { name: "Create policy revision", exact: true })
      .click();
    await expect(
      page.getByText(/Could not confirm the policy revision/),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Create another policy revision" }),
    ).toBeDisabled();
    await page.getByRole("button", { name: "Refresh settings" }).click();
    await expect(
      page.getByRole("button", { name: "Create another policy revision" }),
    ).toBeEnabled();
    await expect(page.getByText(/A revision may already exist/)).toBeVisible();
    expect(writes).toHaveLength(2);
    await page.screenshot({
      path: testInfo.outputPath(`policy-uncertain-${width}.png`),
      fullPage: true,
    });
    await page
      .getByRole("button", { name: "Create another policy revision" })
      .click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(
      page.getByText(
        /The policy revision was created. The settings could not be refreshed/,
      ),
    ).toBeVisible();
    expect(writes).toHaveLength(3);
    expect(writes[2].body).toEqual(writes[1].body);
    await page.screenshot({
      path: testInfo.outputPath(`committed-refresh-${width}.png`),
      fullPage: true,
    });
    await page.getByRole("button", { name: "Refresh settings" }).click();
    await expect(
      page.getByText(/The settings could not be refreshed/),
    ).toHaveCount(0);
    await expect(page.locator(".policy-row")).toHaveCount(2);
    expect(writes).toHaveLength(3);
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

    await page.locator('[data-settings-tab="Search"]').click();
    await expect(page.getByText("Building generation 12")).toBeVisible();
    await page.clock.pauseAt(new Date(initialTime.getTime() + 60_000));
    await expect.poll(() => embeddingReads).toBe(2);
    await page.locator('[data-settings-tab="Tools & sources"]').click();
    await expect(
      page.getByRole("button", { name: "Add source" }),
    ).toBeEnabled();
    releasePoll();
    await finishedPoll;
    // Let the fulfilled fetch settle before advancing past four polling intervals.
    await page.waitForTimeout(100);
    await page.clock.runFor(12_000);
    await page.waitForTimeout(100);
    expect(embeddingReads).toBe(2);
    expect(errors).toEqual([]);
  });
}
