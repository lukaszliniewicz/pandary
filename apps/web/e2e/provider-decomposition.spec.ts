import { expect, test, type Locator, type Page } from "@playwright/test";
import type { Capability, ModelEndpoint, Provider } from "../src/lib/api/types";

function provider(overrides: Partial<Provider> = {}): Provider {
  return {
    id: "vertex-connection",
    version: 1,
    provider_type: "vertex",
    display_name: "Vertex connection",
    base_url: null,
    project: "pandary-test",
    location: "global",
    auth_strategy: "service_account",
    credential_present: true,
    transport_settings: {},
    budget_policy: {
      enforcement_mode: "observe",
      minimum_cost_reservation_usd: "0",
      default_output_token_reservation: 4096,
      media_token_reservation: 1024,
      deny_unpriced_when_capped: true,
    },
    privacy_notes: null,
    timeout_seconds: 60,
    concurrency_limit: 4,
    lifecycle_state: "active",
    health_state: "healthy",
    last_tested_at: null,
    created_at: "2026-08-11T00:00:00Z",
    updated_at: "2026-08-11T00:00:00Z",
    ...overrides,
  };
}

function capability(
  key: string,
  declared_value: unknown,
  effective_value = declared_value,
): Capability {
  return {
    id: `capability-${key}`,
    key,
    declared_value,
    observed_value: effective_value,
    effective_value,
    administrator_override: false,
    test_status: "passed",
    last_verified_at: "2026-08-11T00:00:00Z",
    test_detail: {},
  };
}

function endpoint(overrides: Partial<ModelEndpoint> = {}): ModelEndpoint {
  return {
    id: "active-model",
    version: 4,
    connection_id: "vertex-connection",
    provider_model_id: "gemini-3.6-flash",
    display_alias: "Active Gemini",
    revision: 2,
    api_dialect: "vertex_generate_content",
    lifecycle_state: "active",
    context_limit: 999,
    output_limit: 555,
    pricing: { input: 1.25 },
    rate_limits: { requests_per_minute: 7 },
    reasoning_mapping: { declared: { thinking: "LOW" } },
    default_parameters: {
      temperature: 0.42,
      pandary_structured_output_mode: "json_object",
    },
    image_policy: {
      allowed_intents: ["native", "low", "balanced", "high"],
      default_intent: "high",
      current_intent: "high",
      scope: "global",
      surface: "request",
      explanation: "Vertex image quality fixture.",
    },
    capabilities: [
      capability("input.text", true),
      capability("input.image", false, true),
      capability("output.text", true),
      capability(
        "reasoning.levels",
        ["declared-low", "declared-high"],
        ["observed"],
      ),
      capability("context.tokens", 999, 2048),
    ],
    activated_at: "2026-08-11T00:00:00Z",
    retired_at: null,
    created_at: "2026-08-11T00:00:00Z",
    updated_at: "2026-08-11T00:00:00Z",
    ...overrides,
  };
}

const capabilitySpecs = [
  {
    key: "input.text",
    display_name: "Text input",
    category: "input",
    value_type: "boolean",
    description: "Accepts text prompts.",
  },
  {
    key: "input.image",
    display_name: "Image input",
    category: "input",
    value_type: "boolean",
    description: "Accepts image content.",
  },
  {
    key: "output.text",
    display_name: "Text output",
    category: "output",
    value_type: "boolean",
    description: "Returns text.",
  },
];

async function expectClearNotificationRail(page: Page, dialog: Locator) {
  const notifications = page.getByLabel("Notifications", { exact: true });
  await expect(notifications.locator(".toast").first()).toBeVisible();
  await expect
    .poll(async () => {
      const modal = await dialog.boundingBox();
      const rail = await notifications.boundingBox();
      return modal && rail ? rail.y - (modal.y + modal.height) : -1;
    })
    .toBeGreaterThanOrEqual(8);
}

for (const { width, height } of [
  { width: 1280, height: 900 },
  { width: 390, height: 900 },
  { width: 390, height: 600 },
]) {
  test(`model successor retry and explicit activation at ${width}x${height}`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height });
    await page.clock.install({ time: new Date("2026-10-05T12:00:00Z") });

    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const connection = provider();
    const active = endpoint({
      id: "current-model",
      display_alias: "Shared Gemini",
      revision: 2,
    });
    const tested = endpoint({
      id: "tested-model",
      display_alias: "Shared Gemini",
      revision: 3,
      lifecycle_state: "tested",
      capabilities: [
        capability("input.text", true),
        capability("input.image", true),
        capability("output.text", true),
      ],
    });
    let models = [tested, active];
    const failedAttempts = height === 600 ? 4 : 1;
    const saves: unknown[] = [];
    const writes: string[] = [];
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      let body: unknown = [];
      let status = 200;
      if (request.method() === "POST") writes.push(path);
      if (path === "/api/v1/auth/me")
        body = {
          account_id: "019fc000-0000-7000-8000-000000000010",
          workspace_id: "019fc000-0000-7000-8000-000000000011",
          session_id: "019fc000-0000-7000-8000-000000000012",
          device_id: null,
          role: "owner",
          client_kind: "web",
          expires_at: "2027-09-28T00:00:00Z",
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
      if (path === "/api/v1/review")
        body = { proposals: [], affected_record_count: 0 };
      if (path === "/api/v1/meta")
        body = {
          name: "Pandary",
          descriptor: "A directory for physical things",
          api_version: "v1",
          python_target: "3.14",
        };
      if (path === "/api/v1/ready")
        body = { status: "ready", checks: { database: "ok", migration: "ok" } };

      if (path === "/api/v1/providers") body = [connection];
      if (path === "/api/v1/models") body = models;
      if (path === "/api/v1/capabilities") body = capabilitySpecs;
      if (path === "/api/v1/transcription/settings")
        body = {
          mode: "off",
          model_id: null,
          provider_connection_id: null,
          local_model_id: "parakeet-tdt-0.6b-v3-q8_0",
          version: 1,
        };
      if (path === "/api/v1/transcription/jobs") body = { items: [] };
      if (path === "/api/v1/models" && request.method() === "POST") {
        saves.push(request.postDataJSON());
        if (saves.length <= failedAttempts) {
          status = 503;
          body = { detail: "Draft save failed" };
        } else {
          const draft = endpoint({
            id: "saved-draft",
            revision: 4,
            lifecycle_state: "draft",
          });
          models = [draft, tested, active];
          body = draft;
        }
      }
      if (path === "/api/v1/models/tested-model/activate") {
        models = models.map((m) =>
          m.id === tested.id
            ? { ...m, lifecycle_state: "active" }
            : m.id === active.id
              ? { ...m, lifecycle_state: "retired" }
              : m,
        );
        body = { success: true, detail: "Fixture activation succeeded" };
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    });
    await page.goto("/settings?tab=Models");
    await expect(
      page.getByRole("heading", { name: "Provider connections" }),
    ).toBeVisible();
    await page.clock.pauseAt(new Date("2026-10-05T12:01:00Z"));
    await page
      .getByRole("button", { name: /Vertex connection.*models/ })
      .click();
    await page.getByRole("button", { name: "Edit as successor" }).click();
    const editor = page.getByRole("dialog");
    await expect(editor.getByLabel("Provider model ID")).toBeDisabled();
    await expect(editor.getByLabel("Pandary alias")).toBeDisabled();
    await editor
      .getByText("Advanced immutable configuration", { exact: true })
      .click();
    await editor
      .getByLabel("Default request parameters JSON")
      .fill('{"temperature":0.61,"custom_provider_value":"retain"}');
    await editor.getByRole("checkbox", { name: /Image input/ }).check();
    await editor
      .getByRole("button", { name: "Create successor draft" })
      .click();
    await expect(
      page.getByText("Draft save failed", { exact: true }),
    ).toBeVisible();
    await expect(
      editor.getByLabel("Default request parameters JSON"),
    ).toHaveValue('{"temperature":0.61,"custom_provider_value":"retain"}');
    await expect(
      editor.getByRole("checkbox", { name: /Image input/ }),
    ).toBeChecked();
    await expectClearNotificationRail(page, editor);
    const retryBox = await editor
      .getByRole("button", { name: "Create successor draft" })
      .boundingBox();
    const editorBox = await editor.boundingBox();
    expect(
      retryBox && editorBox
        ? retryBox.y + retryBox.height <= editorBox.y + editorBox.height
        : false,
    ).toBe(true);
    await page.screenshot({
      path: testInfo.outputPath(`provider-dirty-${width}x${height}.png`),
      fullPage: true,
      animations: "disabled",
    });
    await expectClearNotificationRail(page, editor);
    const retry = editor.getByRole("button", {
      name: "Create successor draft",
    });
    // Disabled submit buttons can lose focus during the existing save lifecycle.
    await retry.focus();
    await expect(retry).toBeFocused();
    // Retry immediately while errors remain visible; no expiry wait.
    for (let attempt = 1; attempt < failedAttempts; attempt += 1) {
      await retry.click({ timeout: 1500 });
      await expect(page.locator(".toast.danger")).toHaveCount(attempt + 1);
      await expectClearNotificationRail(page, editor);
    }
    if (failedAttempts > 1) {
      const rail = page.getByLabel("Notifications", { exact: true });
      const box = await rail.boundingBox();
      expect(box?.height).toBeLessThanOrEqual(height * 0.25);
      expect(
        await rail.evaluate((node) => node.scrollHeight > node.clientHeight),
      ).toBe(true);
      await page.screenshot({
        path: testInfo.outputPath("provider-stacked-390x600.png"),
        fullPage: true,
        animations: "disabled",
      });
    }
    await retry.click({ timeout: 1500 });
    await expect(editor).toBeHidden();
    expect(saves).toHaveLength(failedAttempts + 1);
    // Each save creates a draft with a new ID; every edited field stays identical.
    const [first] = saves as Array<Record<string, unknown>>;
    const second = saves.at(-1) as Record<string, unknown>;
    for (const saved of saves as Array<Record<string, unknown>>) {
      expect(saved).toEqual({ ...first, id: saved.id });
    }
    const draftWrites = Array.from(
      { length: failedAttempts + 1 },
      () => "/api/v1/models",
    );
    expect(second).toMatchObject({
      connection_id: connection.id,
      provider_model_id: active.provider_model_id,
      display_alias: active.display_alias,
      revision: 4,
      default_parameters: {
        temperature: 0.61,
        custom_provider_value: "retain",
        pandary_structured_output_mode: "json_object",
      },
    });
    expect(writes).toEqual(draftWrites);
    await page.getByRole("button", { name: "Activate", exact: true }).click();
    const preview = page.getByRole("dialog");
    await expect(
      preview.getByText("Shared Gemini r3 · tested", { exact: true }),
    ).toBeVisible();
    await expect(
      preview.getByText("Shared Gemini r2", { exact: true }),
    ).toBeVisible();
    await expect(
      preview.getByText(/input.image.*declared false.*true/),
    ).toBeVisible();
    const warning = preview.locator(".activation-warning p");
    await expect(warning).toBeVisible();
    await expect(warning).toContainText(
      "does not retarget existing roles or workflows",
    );
    await expect(warning).toContainText("Existing pinned runs remain pinned");
    await expectClearNotificationRail(page, preview);
    await page.screenshot({
      path: testInfo.outputPath(`provider-activation-${width}x${height}.png`),
      fullPage: true,
      animations: "disabled",
    });
    await expectClearNotificationRail(page, preview);
    const beforeDismiss = await preview.boundingBox();
    for (let attempt = 0; attempt < failedAttempts; attempt += 1) {
      await page
        .getByLabel("Notifications", { exact: true })
        .getByRole("button", { name: "Dismiss", exact: true })
        .first()
        .click();
    }
    await expect(
      page.getByText("Draft save failed", { exact: true }),
    ).toBeHidden();
    await expectClearNotificationRail(page, preview);
    await page
      .getByLabel("Notifications", { exact: true })
      .getByRole("button", { name: "Dismiss", exact: true })
      .click();
    await expect(page.locator(".toast")).toHaveCount(0);
    await expect
      .poll(async () => {
        const after = await preview.boundingBox();
        return after && beforeDismiss
          ? after.y + after.height - (beforeDismiss.y + beforeDismiss.height)
          : -1;
      })
      .toBeGreaterThan(0);
    await preview.getByRole("button", { name: "Cancel", exact: true }).click();
    expect(writes).toEqual(draftWrites);
    await page.getByRole("button", { name: "Activate", exact: true }).click();
    await page.getByRole("button", { name: "Confirm activation" }).click();
    await expect(preview).toBeHidden();
    expect(writes).toEqual([
      ...draftWrites,
      "/api/v1/models/tested-model/activate",
    ]);
    expect(errors).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
  });
}
