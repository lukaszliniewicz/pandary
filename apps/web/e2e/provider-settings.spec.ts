import { expect, test, type Page, type Route } from "@playwright/test";

const providerId = "019fc000-0000-7000-8000-000000000001";
const modelId = "019fc000-0000-7000-8000-000000000002";

const defaultBudget = {
  enforcement_mode: "observe",
  minimum_cost_reservation_usd: "0",
  default_output_token_reservation: 4096,
  media_token_reservation: 1024,
  deny_unpriced_when_capped: true,
};

type JsonObject = Record<string, unknown>;

async function mockPandaryApi(page: Page): Promise<{
  providerRequest: () => JsonObject | null;
  modelRequest: () => JsonObject | null;
}> {
  let createdProvider: JsonObject | null = null;
  let createdModel: JsonObject | null = null;
  let providerRequest: JsonObject | null = null;
  let modelRequest: JsonObject | null = null;

  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const method = request.method();
    const now = "2026-08-08T08:00:00Z";

    if (path === "/api/v1/auth/me") {
      return json(route, {
        account_id: "019fc000-0000-7000-8000-000000000010",
        workspace_id: "019fc000-0000-7000-8000-000000000011",
        session_id: "019fc000-0000-7000-8000-000000000012",
        device_id: null,
        role: "owner",
        client_kind: "web",
        expires_at: "2027-09-08T08:00:00Z",
        account: {
          id: "019fc000-0000-7000-8000-000000000010",
          email: "owner@example.test",
          display_name: "Pandary owner",
          must_change_password: false,
        },
        workspace: {
          id: "019fc000-0000-7000-8000-000000000011",
          name: "Workshop",
          slug: "workshop",
        },
      });
    }
    if (path === "/api/v1/health") return json(route, { status: "ok" });
    if (path === "/api/v1/review")
      return json(route, { proposals: [], affected_record_count: 0 });
    if (path === "/api/v1/meta") {
      return json(route, {
        name: "Pandary",
        descriptor: "A directory for physical things",
        api_version: "v1",
        python_target: "3.14",
      });
    }
    if (path === "/api/v1/ready") {
      return json(route, {
        status: "ready",
        checks: { database: "ok", migration: "ok" },
      });
    }
    if (path === "/api/v1/transcription/settings")
      return json(route, {
        mode: "off",
        model_id: null,
        provider_connection_id: null,
        local_model_id: "parakeet-tdt-0.6b-v3-q8_0",
        version: 1,
      });
    if (path === "/api/v1/transcription/jobs")
      return json(route, { items: [] });
    if (path === "/api/v1/models/image-policy")
      return json(route, {
        allowed_intents: ["native"],
        default_intent: "native",
        current_intent: "native",
        scope: "global",
        surface: "native",
        explanation: "Fixture endpoint uses native image handling.",
      });
    if (path === "/api/v1/capabilities") return json(route, []);
    if (path === "/api/v1/models/presets") return json(route, []);
    if (path === "/api/v1/providers" && method === "GET") {
      return json(route, createdProvider ? [createdProvider] : []);
    }
    if (path === "/api/v1/models" && method === "GET") {
      return json(route, createdModel ? [createdModel] : []);
    }
    if (path === "/api/v1/providers" && method === "POST") {
      providerRequest = request.postDataJSON() as JsonObject;
      createdProvider = {
        id: providerId,
        version: 1,
        provider_type: providerRequest.provider_type,
        display_name: providerRequest.display_name,
        base_url: providerRequest.base_url,
        project: providerRequest.project,
        location: providerRequest.location,
        auth_strategy: providerRequest.auth_strategy,
        credential_present: true,
        transport_settings: providerRequest.transport_settings,
        budget_policy: providerRequest.budget_policy ?? defaultBudget,
        privacy_notes: null,
        timeout_seconds: providerRequest.timeout_seconds,
        concurrency_limit: providerRequest.concurrency_limit,
        lifecycle_state: "draft",
        health_state: "untested",
        last_tested_at: null,
        created_at: now,
        updated_at: now,
      };
      return json(route, createdProvider, 201);
    }
    if (path === "/api/v1/models" && method === "POST") {
      modelRequest = request.postDataJSON() as JsonObject;
      createdModel = {
        id: modelId,
        version: 1,
        ...modelRequest,
        lifecycle_state: "draft",
        capabilities: [],
        activated_at: null,
        retired_at: null,
        created_at: now,
        updated_at: now,
      };
      return json(route, createdModel, 201);
    }
    return json(route, { detail: `Unmocked ${method} ${path}` }, 501);
  });

  return {
    providerRequest: () => providerRequest,
    modelRequest: () => modelRequest,
  };
}

async function json(route: Route, body: unknown, status = 200): Promise<void> {
  await route.fulfill({
    status,
    contentType: "application/json",
    body: JSON.stringify(body),
  });
}

test("creates a Vertex service-account provider and a bare-ID Gemini model without a 404", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const requests = await mockPandaryApi(page);
  await page.goto("/settings?tab=Models");
  await expect(
    page.getByRole("heading", { name: "Provider connections" }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Add connection" }).click();
  const providerDialog = page.getByRole("dialog");
  await providerDialog.getByLabel("Provider profile").selectOption("vertex");
  await providerDialog.getByLabel("Display name").fill("Garage Vertex");
  await providerDialog.getByPlaceholder("Paste the JSON object").fill(
    JSON.stringify({
      type: "service_account",
      project_id: "pandary-vertex-project",
      private_key_id: "not-a-real-secret",
    }),
  );

  const project = providerDialog.getByLabel("Google Cloud project");
  await expect(project).toBeDisabled();
  await expect(project).toHaveValue("pandary-vertex-project");
  await providerDialog.getByRole("button", { name: "Save provider" }).click();
  await expect(page.getByText("Garage Vertex", { exact: true })).toBeVisible();

  expect(requests.providerRequest()).toMatchObject({
    provider_type: "vertex",
    display_name: "Garage Vertex",
    base_url: null,
    project: "pandary-vertex-project",
    location: "global",
    auth_strategy: "service_account",
    credentials: {
      service_account: {
        project_id: "pandary-vertex-project",
      },
    },
  });

  await page.getByRole("button", { name: /Garage Vertex/ }).click();
  await page.getByRole("button", { name: "Add manually" }).click();
  const modelDialog = page.getByRole("dialog");
  await expect(modelDialog.getByLabel("API dialect")).toHaveValue(
    "vertex_generate_content",
  );
  await modelDialog.getByLabel("Provider model ID").fill("gemini-3.6-flash");
  await modelDialog.getByLabel("Pandary alias").fill("Fast garage classifier");
  await modelDialog.getByRole("button", { name: "Create model draft" }).click();

  await expect(
    page.getByText("Fast garage classifier", { exact: false }),
  ).toBeVisible();
  expect(requests.modelRequest()).toMatchObject({
    connection_id: providerId,
    provider_model_id: "gemini-3.6-flash",
    display_alias: "Fast garage classifier",
    revision: 1,
    api_dialect: "vertex_generate_content",
  });
  expect(errors).toEqual([]);
});
