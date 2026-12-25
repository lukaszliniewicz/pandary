// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/svelte";
import { tick } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  Capability,
  ModelEndpoint,
  ModelPreset,
  Provider,
} from "$lib/api/types";
import { confirmation } from "$lib/confirm.svelte";
import ProviderSettings from "./ProviderSettings.svelte";

const { apiMock, notifyMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  notifyMock: vi.fn(),
}));

vi.mock("$lib/api/client", () => ({
  api: apiMock,
  ApiError: class extends Error {
    constructor(
      message: string,
      readonly status: number,
    ) {
      super(message);
    }
  },
}));
vi.mock("$lib/browserCrypto", () => ({ newUuid: vi.fn(() => "generated-id") }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));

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

function preset(overrides: Partial<ModelPreset> = {}): ModelPreset {
  return {
    key: "fixture-gemini-36-flash",
    display_name: "Gemini 3.6 Flash fixture",
    provider_types: ["vertex"],
    provider_model_ids: ["gemini-3.6-flash"],
    api_dialect: "vertex_generate_content",
    context_limit: 123456,
    output_limit: 6543,
    capabilities: {
      "input.text": true,
      "input.image": true,
      "output.text": true,
      "output.structured": true,
      "reasoning.levels": ["fixture-low", "fixture-high"],
      "context.tokens": 123456,
    },
    pricing: { fixture_pricing: "exact-value" },
    rate_limits: { fixture_rate_limit: 17 },
    reasoning_mapping: { "fixture-low": { thinking: "LOW" } },
    default_parameters: { temperature: 0.23 },
    image_policy: {
      allowed_intents: ["native", "low", "balanced", "high"],
      default_intent: "high",
      current_intent: "high",
      scope: "global",
      surface: "request",
      explanation: "Vertex image quality fixture.",
    },
    evidence: { verified_at: "2026-08-10" },
    ...overrides,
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

interface SetupOptions {
  providers?: Provider[];
  presets?: ModelPreset[];
  modelLoads?: ModelEndpoint[][];
  createdModel?: ModelEndpoint;
  onRequest?: (
    path: string,
    options?: { method?: string; json?: unknown },
  ) => unknown;
}

function setup({
  providers = [provider()],
  presets = [preset()],
  modelLoads = [[]],
  createdModel = endpoint({
    id: "new-model",
    lifecycle_state: "draft",
    revision: 1,
  }),
  onRequest,
}: SetupOptions = {}): void {
  let modelLoad = 0;
  apiMock.mockImplementation(
    async (path: string, options?: { method?: string; json?: unknown }) => {
      const response = onRequest?.(path, options);
      if (response !== undefined) return response;
      if (path === "/providers") return providers;
      if (path === "/models/presets") return presets;
      if (path === "/capabilities") return capabilitySpecs;
      if (path === "/models") {
        if (options?.method === "POST") return createdModel;
        const result = modelLoads[Math.min(modelLoad, modelLoads.length - 1)];
        modelLoad += 1;
        return result;
      }
      throw new Error(`Unexpected API request: ${path}`);
    },
  );
}

async function openManualModel(): Promise<void> {
  render(ProviderSettings);
  await screen.findByText("Vertex connection");
  await fireEvent.click(
    screen.getByRole("button", { name: /Vertex connection/ }),
  );
  await fireEvent.click(screen.getByRole("button", { name: "Add manually" }));
  await screen.findByRole("dialog");
}

async function submitModel(): Promise<void> {
  const button = screen.getByRole("button", {
    name: /Create (model|successor) draft/,
  });
  const form = button.closest("form");
  if (!form) throw new Error("Model form is missing");
  await fireEvent.submit(form);
}

async function openCredentialRotation(): Promise<void> {
  render(ProviderSettings);
  await screen.findByText("Vertex connection");
  await fireEvent.click(
    screen.getByRole("button", { name: /Vertex connection/ }),
  );
  await fireEvent.click(
    screen.getByRole("button", { name: "Replace authentication" }),
  );
  await screen.findByRole("dialog");
}

async function openAdvancedModelDetails(): Promise<void> {
  const details = screen
    .getByText("Advanced model details")
    .closest("details") as HTMLDetailsElement | null;
  if (!details) throw new Error("Advanced model details are missing");
  details.open = true;
  await fireEvent(details, new Event("toggle"));
  await tick();
}

async function submitCredentialRotation(): Promise<void> {
  const button = screen.getByRole("button", { name: "Validate and replace" });
  const form = button.closest("form");
  if (!form) throw new Error("Credential rotation form is missing");
  await fireEvent.submit(form);
}

beforeEach(() => {
  apiMock.mockReset();
  notifyMock.mockReset();
});

afterEach(() => cleanup());

describe("preset-first model setup and immutable successors", () => {
  it("retains edited successor defaults and capabilities across a failed save", async () => {
    const active = endpoint();
    const saves: unknown[] = [];
    setup({
      modelLoads: [[active]],
      onRequest(path, options) {
        if (path === "/models" && options?.method === "POST") {
          saves.push(structuredClone(options.json));
          if (saves.length === 1) throw new Error("Draft save failed");
          return endpoint({
            id: "retry-draft",
            revision: 3,
            lifecycle_state: "draft",
          });
        }
        return undefined;
      },
    });
    render(ProviderSettings);
    await fireEvent.click(
      await screen.findByRole("button", { name: /Vertex connection/ }),
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Edit as successor" }),
    );
    await fireEvent.input(
      screen.getByLabelText("Default request parameters JSON"),
      {
        target: {
          value: '{"temperature":0.61,"custom_provider_value":"retain"}',
        },
      },
    );
    await fireEvent.click(
      screen.getByRole("checkbox", { name: /Image input/ }),
    );
    await submitModel();
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith("Draft save failed", "danger"),
    );
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(
      screen.getByLabelText("Default request parameters JSON"),
    ).toHaveProperty(
      "value",
      '{"temperature":0.61,"custom_provider_value":"retain"}',
    );
    expect(
      screen.getByRole("checkbox", { name: /Image input/ }),
    ).toHaveProperty("checked", true);
    await submitModel();
    await waitFor(() => expect(saves).toHaveLength(2));
    expect(saves[1]).toEqual(saves[0]);
    expect(saves[0]).toMatchObject({
      revision: 3,
      default_parameters: {
        temperature: 0.61,
        custom_provider_value: "retain",
        pandary_structured_output_mode: "json_object",
      },
      capabilities: expect.arrayContaining([
        { key: "input.image", value: true },
      ]),
    });
    expect(
      apiMock.mock.calls.some(([path]) =>
        /\/(activate|retire)$/.test(String(path)),
      ),
    ).toBe(false);
  });

  it("serializes OpenRouter routing without blank list entries or absent price limits", async () => {
    setup();
    render(ProviderSettings);
    await screen.findByText("Vertex connection");
    await fireEvent.click(
      screen.getByRole("button", { name: "Add connection" }),
    );
    await fireEvent.change(screen.getByLabelText("Provider profile"), {
      target: { value: "openrouter" },
    });
    await fireEvent.input(screen.getByLabelText(/Preferred provider order/), {
      target: { value: " google, , anthropic " },
    });
    await fireEvent.input(screen.getByLabelText(/Allow only providers/), {
      target: { value: " google, " },
    });
    await fireEvent.input(screen.getByLabelText(/Accepted quantizations/), {
      target: { value: " fp8, , bf16 " },
    });
    await fireEvent.input(screen.getByLabelText(/Maximum prompt price/), {
      target: { value: "1.5" },
    });
    await fireEvent.change(screen.getByLabelText("Sort endpoints by"), {
      target: { value: "price" },
    });
    const button = screen.getByRole("button", { name: "Save provider" });
    const form = button.closest("form");
    if (!form) throw new Error("Provider form is missing");
    await fireEvent.submit(form);
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/providers",
        expect.objectContaining({
          method: "POST",
          json: expect.objectContaining({
            provider_type: "openrouter",
            transport_settings: {
              allow_private_network: false,
              http_referer: "",
              app_title: "Pandary",
              user_catalogue: true,
              provider_routing: {
                allow_fallbacks: true,
                require_parameters: true,
                data_collection: "deny",
                sort: "price",
                order: ["google", "anthropic"],
                only: ["google"],
                quantizations: ["fp8", "bf16"],
                max_price: { prompt: 1.5 },
              },
            },
          }),
        }),
      ),
    );
  });

  it("keeps configured model rows text-led while retaining their actions", async () => {
    const active = endpoint();
    setup({ modelLoads: [[active]] });
    render(ProviderSettings);

    await screen.findByText("Vertex connection");
    await fireEvent.click(
      screen.getByRole("button", { name: /Vertex connection/ }),
    );

    const modelRow = screen.getByText("Active Gemini").closest(".model-row");
    expect(modelRow).toBeTruthy();
    expect(modelRow?.querySelector(".model-icon")).toBeNull();
    expect(
      screen.getByRole("button", { name: "Edit as successor" }),
    ).toBeTruthy();
  });

  it("offers and applies an exact compatible preset while raw controls remain hidden", async () => {
    setup();
    await openManualModel();

    expect(screen.getByLabelText("Generation model setup")).toHaveProperty(
      "value",
      "fixture-gemini-36-flash",
    );
    expect(screen.getByText(/Applied model ID gemini-3.6-flash/)).toBeTruthy();
    expect(screen.queryByText("Declared capabilities")).toBeNull();
    expect(screen.queryByLabelText("Pricing JSON")).toBeNull();
  });

  it("posts the exact Gemini 3.6 Flash preset values returned by the API fixture", async () => {
    const fixture = preset();
    setup({ presets: [fixture] });
    await openManualModel();
    await submitModel();

    const createCall = apiMock.mock.calls.find(
      ([path, options]) => path === "/models" && options?.method === "POST",
    );
    expect(createCall).toBeTruthy();
    const payload = createCall?.[1]?.json as Record<string, unknown>;
    expect(payload).toMatchObject({
      connection_id: "vertex-connection",
      provider_model_id: "gemini-3.6-flash",
      display_alias: "Gemini 3.6 Flash fixture",
      api_dialect: fixture.api_dialect,
      context_limit: fixture.context_limit,
      output_limit: fixture.output_limit,
      pricing: fixture.pricing,
      rate_limits: fixture.rate_limits,
      reasoning_mapping: fixture.reasoning_mapping,
    });
    expect(payload.default_parameters).toMatchObject(
      fixture.default_parameters,
    );
    expect(payload.capabilities).toEqual([
      { key: "input.text", value: true },
      { key: "input.image", value: true },
      { key: "output.text", value: true },
      { key: "reasoning.levels", value: ["fixture-low", "fixture-high"] },
      { key: "context.tokens", value: 123456 },
    ]);
  });

  it("keeps the backend-owned image choice and raw JSON in one canonical successor payload", async () => {
    setup();
    await openManualModel();
    await openAdvancedModelDetails();
    expect(screen.getByRole("dialog")).toBeTruthy();

    const quality = screen.getByLabelText("Image quality");
    expect(quality).toHaveProperty("value", "high");
    await fireEvent.change(quality, { target: { value: "low" } });
    expect(
      screen.getByLabelText("Default request parameters JSON"),
    ).toHaveProperty("value", expect.stringContaining('"intent": "low"'));

    await fireEvent.input(
      screen.getByLabelText("Default request parameters JSON"),
      {
        target: {
          value: JSON.stringify({
            temperature: 0.18,
            pandary_media_policy: {
              schema: "pandary.media-policy.v1",
              image: { intent: "balanced", scope: "global" },
            },
          }),
        },
      },
    );
    expect(quality).toHaveProperty("value", "balanced");

    await fireEvent.change(quality, { target: { value: "high" } });
    await submitModel();

    const payload = apiMock.mock.calls.find(
      ([path, options]) => path === "/models" && options?.method === "POST",
    )?.[1]?.json as Record<string, unknown>;
    expect(payload.default_parameters).toEqual({
      temperature: 0.18,
      pandary_media_policy: {
        schema: "pandary.media-policy.v1",
        image: { intent: "high", scope: "global" },
      },
      pandary_structured_output_mode: "json_object",
    });
  });

  it("shows server guidance instead of a false request control for native-only image handling", async () => {
    const local = endpoint({
      connection_id: "local-connection",
      provider_model_id: "qwen-local-vl",
      display_alias: "Local vision",
      image_policy: {
        allowed_intents: ["native"],
        default_intent: "native",
        current_intent: "native",
        scope: "provider_native",
        surface: "runtime",
        explanation: "Configure image budgets on the server.",
      },
      capabilities: [
        capability("input.text", true),
        capability("input.image", true),
        capability("output.text", true),
      ],
    });
    setup({
      providers: [
        provider({
          id: "local-connection",
          provider_type: "llama_cpp",
          display_name: "Local llama.cpp",
        }),
      ],
      modelLoads: [[local]],
    });
    render(ProviderSettings);
    await screen.findByText("Local llama.cpp");
    await fireEvent.click(
      screen.getByRole("button", { name: /Local llama\.cpp/ }),
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Edit as successor" }),
    );

    expect(screen.getByText(/Provider-native image handling/)).toBeTruthy();
    expect(
      screen.getByText(/Configure image budgets on the server/),
    ).toBeTruthy();
    expect(screen.queryByLabelText("Image quality")).toBeNull();
  });

  it("seeds and persists image quality through an immutable successor without dropping other defaults", async () => {
    const active = endpoint({
      default_parameters: {
        temperature: 0.42,
        custom_provider_value: "keep-me",
        pandary_media_policy: {
          schema: "pandary.media-policy.v1",
          image: { intent: "low", scope: "global" },
        },
      },
      capabilities: [
        capability("input.text", true),
        capability("input.image", true),
        capability("output.text", true),
      ],
    });
    const successor = endpoint({
      id: "image-successor",
      lifecycle_state: "draft",
      revision: 3,
    });
    setup({
      modelLoads: [[active], [successor, active]],
      createdModel: successor,
    });
    render(ProviderSettings);
    await screen.findByText("Vertex connection");
    await fireEvent.click(
      screen.getByRole("button", { name: /Vertex connection/ }),
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Edit as successor" }),
    );

    const quality = screen.getByLabelText("Image quality");
    expect(quality).toHaveProperty("value", "low");
    await fireEvent.change(quality, { target: { value: "high" } });
    await submitModel();

    const payload = apiMock.mock.calls.find(
      ([path, options]) => path === "/models" && options?.method === "POST",
    )?.[1]?.json as Record<string, unknown>;
    expect(payload.default_parameters).toEqual({
      temperature: 0.42,
      custom_provider_value: "keep-me",
      pandary_media_policy: {
        schema: "pandary.media-policy.v1",
        image: { intent: "high", scope: "global" },
      },
      pandary_structured_output_mode: "json_object",
    });
  });

  it("reveals the existing low-level controls only after Custom / Advanced is chosen", async () => {
    setup();
    await openManualModel();
    await fireEvent.change(screen.getByLabelText("Generation model setup"), {
      target: { value: "custom" },
    });
    await tick();

    expect(screen.getByText("Declared capabilities")).toBeTruthy();
    expect(screen.getByLabelText("API dialect")).toBeTruthy();
    expect(screen.getByLabelText("Pricing JSON")).toBeTruthy();
    expect(screen.getByLabelText("Reasoning mapping JSON")).toBeTruthy();
  });

  it("creates a declared-capability successor without changing the old active revision", async () => {
    const active = endpoint();
    const draft = endpoint({
      id: "successor-draft",
      revision: 3,
      lifecycle_state: "draft",
      activated_at: null,
    });
    setup({ modelLoads: [[active], [draft, active]], createdModel: draft });
    render(ProviderSettings);
    await screen.findByText("Vertex connection");
    await fireEvent.click(
      screen.getByRole("button", { name: /Vertex connection/ }),
    );
    await screen.findByText("Active Gemini");
    await fireEvent.click(
      screen.getByRole("button", { name: "Edit as successor" }),
    );
    await screen.findByRole("dialog");

    expect(screen.getByLabelText("Provider model ID")).toHaveProperty(
      "value",
      "gemini-3.6-flash",
    );
    expect(screen.getByLabelText("Pandary alias")).toHaveProperty(
      "value",
      "Active Gemini",
    );
    expect(screen.getByLabelText("Declared context tokens")).toHaveProperty(
      "value",
      "999",
    );
    expect(
      screen.getByLabelText("Reasoning levels comma-separated"),
    ).toHaveProperty("value", "declared-low, declared-high");
    expect(
      screen.getByRole("checkbox", { name: /Image input/ }),
    ).toHaveProperty("checked", false);

    await submitModel();

    const createCall = apiMock.mock.calls.find(
      ([path, options]) => path === "/models" && options?.method === "POST",
    );
    const payload = createCall?.[1]?.json as Record<string, unknown>;
    expect(payload).toMatchObject({
      connection_id: active.connection_id,
      provider_model_id: active.provider_model_id,
      display_alias: active.display_alias,
      revision: 3,
      api_dialect: active.api_dialect,
      context_limit: active.context_limit,
      output_limit: active.output_limit,
      pricing: active.pricing,
      rate_limits: active.rate_limits,
      reasoning_mapping: active.reasoning_mapping,
    });
    expect(payload.default_parameters).toMatchObject(active.default_parameters);
    expect(payload.capabilities).toEqual([
      { key: "input.text", value: true },
      { key: "input.image", value: false },
      { key: "output.text", value: true },
      {
        key: "reasoning.levels",
        value: ["declared-low", "declared-high"],
      },
      { key: "context.tokens", value: 999 },
    ]);
    expect(
      apiMock.mock.calls.some(([path]) =>
        /\/(activate|retire)$/.test(String(path)),
      ),
    ).toBe(false);
    expect(
      apiMock.mock.calls.some(([, options]) => options?.method === "PUT"),
    ).toBe(false);
    expect(notifyMock).toHaveBeenCalledWith(
      "New draft revision 3 created. The current active revision is unchanged; test it before activation.",
      "positive",
    );
    await waitFor(() =>
      expect(screen.getAllByText("Active Gemini")).toHaveLength(2),
    );
    expect(screen.getByText("active")).toBeTruthy();
    expect(screen.getByText("draft")).toBeTruthy();
  });

  it("previews a model activation until confirmation, then posts the exact endpoint once", async () => {
    const current = endpoint({
      id: "current-model",
      display_alias: "Shared Gemini",
      revision: 2,
      context_limit: 999,
      output_limit: 555,
      capabilities: [
        capability("input.text", true),
        capability("input.image", false),
        capability("output.text", true),
      ],
    });
    const target = endpoint({
      id: "tested-model",
      display_alias: "Shared Gemini",
      revision: 3,
      lifecycle_state: "tested",
      context_limit: 1234,
      output_limit: 456,
      pricing: { input_usd_per_million: 1.25 },
      capabilities: [
        capability("input.text", true),
        capability("input.image", true),
        capability("output.text", true),
      ],
    });
    setup({
      modelLoads: [
        [target, current],
        [target, current],
      ],
      onRequest(path, options) {
        if (
          path === "/models/tested-model/activate" &&
          options?.method === "POST"
        ) {
          return endpoint({
            ...target,
            lifecycle_state: "active",
            activated_at: "2026-08-11T01:00:00Z",
          });
        }
        return undefined;
      },
    });

    render(ProviderSettings);
    await screen.findByText("Vertex connection");
    await fireEvent.click(
      screen.getByRole("button", { name: /Vertex connection/ }),
    );
    await fireEvent.click(screen.getByRole("button", { name: "Activate" }));

    expect(await screen.findByText("Activate model revision")).toBeTruthy();
    expect(screen.getByText("Shared Gemini r3 · tested")).toBeTruthy();
    expect(screen.getByText("Shared Gemini r2")).toBeTruthy();
    expect(screen.getByText("1,234 / 456 tokens")).toBeTruthy();
    expect(screen.getByText(/input_usd_per_million: 1\.25/)).toBeTruthy();
    const previewText = screen
      .getByText("Activate model revision")
      .closest(".modal")
      ?.textContent?.replace(/\s+/g, " ");
    expect(previewText).toContain(
      "input.image · declared false → true · effective false → true",
    );
    expect(
      screen.getByText(
        /does not retarget existing roles or workflows.*Existing pinned runs remain pinned/,
      ),
    ).toBeTruthy();
    expect(
      apiMock.mock.calls.some(
        ([path]) => path === "/models/tested-model/activate",
      ),
    ).toBe(false);

    await fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(
      apiMock.mock.calls.some(
        ([path]) => path === "/models/tested-model/activate",
      ),
    ).toBe(false);

    await fireEvent.click(screen.getByRole("button", { name: "Activate" }));
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm activation" }),
    );

    await waitFor(() =>
      expect(
        apiMock.mock.calls.filter(
          ([path, options]) =>
            path === "/models/tested-model/activate" &&
            options?.method === "POST",
        ),
      ).toHaveLength(1),
    );
    expect(
      apiMock.mock.calls.some(
        ([path, options]) =>
          path === "/models/current-model/retire" || options?.method === "PUT",
      ),
    ).toBe(false);
  });

  it("restores a retired model only as a persisted-field successor draft", async () => {
    const retired = endpoint({
      id: "retired-model",
      display_alias: "Retired Gemini",
      revision: 4,
      lifecycle_state: "retired",
      retired_at: "2026-08-11T01:00:00Z",
    });
    const restoredDraft = endpoint({
      ...retired,
      id: "restored-draft",
      revision: 5,
      lifecycle_state: "draft",
      retired_at: null,
    });
    setup({
      modelLoads: [[retired], [restoredDraft, retired]],
      createdModel: restoredDraft,
    });

    render(ProviderSettings);
    await screen.findByText("Vertex connection");
    await fireEvent.click(
      screen.getByRole("button", { name: /Vertex connection/ }),
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Restore as successor" }),
    );
    expect(
      screen.getByText(
        /Restore creates a new draft successor from this retired revision\. The active revision remains unchanged\./,
      ),
    ).toBeTruthy();
    expect(screen.getByLabelText("Provider model ID")).toHaveProperty(
      "value",
      retired.provider_model_id,
    );
    expect(screen.getByLabelText("Pandary alias")).toHaveProperty(
      "value",
      retired.display_alias,
    );

    await submitModel();

    const createCall = apiMock.mock.calls.find(
      ([path, options]) => path === "/models" && options?.method === "POST",
    );
    expect(createCall?.[1]?.json).toMatchObject({
      connection_id: retired.connection_id,
      provider_model_id: retired.provider_model_id,
      display_alias: retired.display_alias,
      revision: 5,
      api_dialect: retired.api_dialect,
      context_limit: retired.context_limit,
      output_limit: retired.output_limit,
      pricing: retired.pricing,
      rate_limits: retired.rate_limits,
      reasoning_mapping: retired.reasoning_mapping,
      default_parameters: retired.default_parameters,
    });
    expect(
      (createCall?.[1]?.json as Record<string, unknown>).capabilities,
    ).toEqual([
      { key: "input.text", value: true },
      { key: "input.image", value: false },
      { key: "output.text", value: true },
      {
        key: "reasoning.levels",
        value: ["declared-low", "declared-high"],
      },
      { key: "context.tokens", value: 999 },
    ]);
    expect(
      apiMock.mock.calls.some(
        ([path, options]) =>
          path === "/models/retired-model/activate" ||
          options?.method === "PUT",
      ),
    ).toBe(false);
  });

  it("keeps embedding endpoint setup available and separate from activating its projection", async () => {
    setup();
    await openManualModel();
    await fireEvent.click(
      screen.getByRole("button", { name: "Set up an embedding endpoint" }),
    );
    await tick();

    expect(
      screen.getByText(/This creates an embedding endpoint only/),
    ).toBeTruthy();
    expect(screen.getByText("Embedding profile")).toBeTruthy();
    expect(
      screen.getByRole("option", {
        name: /^Gemini Embedding 2 · multimodal/,
      }),
    ).toBeTruthy();
    expect(
      screen.getByRole("option", {
        name: /^SigLIP 2 base · local ONNX server · 768 dimensions/,
      }),
    ).toBeTruthy();
    expect(
      screen.getByText(
        /separate projection under Search is tested and activated/,
      ),
    ).toBeTruthy();
  });
});

describe("OpenAI-compatible connection templates", () => {
  it.each([
    ["Xiaomi MiMo", "Xiaomi MiMo", "https://api.xiaomimimo.com/v1"],
    ["MiniMax", "MiniMax", "https://api.minimax.io/v1"],
  ])(
    "saves %s through the explicit OpenAI-compatible transport template",
    async (buttonName, displayName, baseUrl) => {
      setup({ providers: [] });
      render(ProviderSettings);
      await screen.findByText("No model provider yet");

      await fireEvent.click(screen.getByRole("button", { name: buttonName }));
      await screen.findByRole("dialog");
      expect(
        screen.getByLabelText("OpenAI-compatible connection template"),
      ).toHaveProperty(
        "value",
        buttonName === "Xiaomi MiMo" ? "mimo" : "minimax",
      );
      expect(screen.getByLabelText("Provider base URL")).toHaveProperty(
        "value",
        baseUrl,
      );
      expect(
        screen.getByText(
          /preserves exact provider-scoped model IDs and discovers \/models/i,
        ),
      ).toBeTruthy();
      if (buttonName === "MiniMax") {
        expect(
          screen.getByText(
            /MiniMax M3 supports an exact image-detail adapter/i,
          ),
        ).toBeTruthy();
      }

      const submit = screen.getByRole("button", { name: "Save provider" });
      const form = submit.closest("form");
      if (!form) throw new Error("Provider form is missing");
      await fireEvent.submit(form);

      await waitFor(() =>
        expect(
          apiMock.mock.calls.find(
            ([path, options]) =>
              path === "/providers" && options?.method === "POST",
          )?.[1]?.json,
        ).toMatchObject({
          provider_type: "openai_compatible",
          display_name: displayName,
          base_url: baseUrl,
          auth_strategy: "api_key",
          transport_settings: {
            allow_private_network: false,
            compatibility_profile:
              buttonName === "Xiaomi MiMo" ? "xiaomi_mimo" : "minimax",
          },
        }),
      );
    },
  );
});

describe("server-owned manual image policy lookup", () => {
  it("looks up the exact direct OpenAI manual identity before showing its supported selector", async () => {
    const directOpenAi = provider({
      id: "openai-connection",
      provider_type: "openai",
      display_name: "Direct OpenAI",
      base_url: "https://api.openai.com/v1",
      auth_strategy: "api_key",
    });
    setup({
      providers: [directOpenAi],
      presets: [],
      onRequest(path) {
        if (!path.startsWith("/models/image-policy?")) return undefined;
        return {
          allowed_intents: ["native", "low", "high"],
          default_intent: "native",
          current_intent: "native",
          scope: "per_part",
          surface: "request",
          explanation: "Direct OpenAI image detail fixture.",
        };
      },
    });
    render(ProviderSettings);
    await screen.findByText("Direct OpenAI");
    await fireEvent.click(
      screen.getByRole("button", { name: /Direct OpenAI/ }),
    );
    await fireEvent.click(screen.getByRole("button", { name: "Add manually" }));

    const modelId = screen.getByLabelText("Provider model ID");
    await fireEvent.input(modelId, { target: { value: "gpt-4.1-mini" } });
    await fireEvent.blur(modelId);
    await waitFor(() =>
      expect(
        apiMock.mock.calls.some(([path]) =>
          String(path).includes(
            "connection_id=openai-connection&provider_model_id=gpt-4.1-mini&api_dialect=openai_responses",
          ),
        ),
      ).toBe(true),
    );
    await fireEvent.click(
      screen.getByRole("checkbox", { name: /Image input/ }),
    );

    expect(screen.getByLabelText("Image quality")).toHaveProperty(
      "value",
      "native",
    );
  });

  it("clears the Gemini policy immediately and falls back to native guidance for an unsupported manual ID", async () => {
    setup({
      onRequest(path) {
        if (!path.startsWith("/models/image-policy?")) return undefined;
        return {
          allowed_intents: ["native"],
          default_intent: "native",
          current_intent: "native",
          scope: "provider_native",
          surface: "native",
          explanation: "No reviewed mapping for this model.",
        };
      },
    });
    await openManualModel();
    await openAdvancedModelDetails();
    expect(screen.getByLabelText("Image quality")).toHaveProperty(
      "value",
      "high",
    );

    const modelId = screen.getByLabelText("Provider model ID");
    await fireEvent.input(modelId, { target: { value: "gemini-unreviewed" } });
    expect(screen.queryByLabelText("Image quality")).toBeNull();
    await fireEvent.blur(modelId);
    await waitFor(() =>
      expect(
        screen.getByText(/No reviewed mapping for this model/),
      ).toBeTruthy(),
    );
    expect(screen.queryByLabelText("Image quality")).toBeNull();
    expect(
      screen.getByLabelText("Default request parameters JSON"),
    ).toHaveProperty(
      "value",
      expect.not.stringContaining("pandary_media_policy"),
    );
  });
});

describe("provider model discovery", () => {
  it("keeps models under the provider whose browse opened last", async () => {
    const pending = new Map<string, (value: unknown) => void>();
    const providers = [
      provider({
        id: "provider-one",
        display_name: "Provider One",
        provider_type: "openai",
      }),
      provider({
        id: "provider-two",
        display_name: "Provider Two",
        provider_type: "openai",
      }),
    ];
    setup({
      providers,
      onRequest(path) {
        const match =
          /^\/providers\/(provider-(?:one|two))\/discover-models$/.exec(path);
        if (!match) return undefined;
        return new Promise((resolve) => pending.set(match[1]!, resolve));
      },
    });
    render(ProviderSettings);
    await screen.findByText("Provider One");
    await fireEvent.click(screen.getByRole("button", { name: /Provider One/ }));
    await fireEvent.click(
      screen.getByRole("button", { name: "Browse models" }),
    );
    expect(
      await screen.findByText("Fetching the provider catalogue…"),
    ).toBeTruthy();
    const dialog = screen.getByRole("dialog");
    await fireEvent.click(
      within(dialog).getAllByRole("button", { name: "Close" })[0]!,
    );
    await fireEvent.click(screen.getByRole("button", { name: /Provider Two/ }));
    await fireEvent.click(
      screen.getByRole("button", { name: "Browse models" }),
    );
    await screen.findByText("Fetching the provider catalogue…");

    pending.get("provider-one")?.({
      success: true,
      detail: "One catalogue",
      latency_ms: 1,
      status_code: 200,
      models: [
        {
          provider_model_id: "model-one",
          display_name: "Model One",
          suggested_api_dialect: "openai_chat",
          owned_by: null,
          lifecycle_state: null,
          metadata: {},
          image_policy: null,
        },
      ],
      truncated: false,
      diagnostics: {},
    });
    await new Promise((resolve) => setTimeout(resolve, 0));
    await tick();
    expect(screen.queryByText("Model One")).toBeNull();
    expect(screen.getByText("Fetching the provider catalogue…")).toBeTruthy();

    pending.get("provider-two")?.({
      success: true,
      detail: "Two catalogue",
      latency_ms: 1,
      status_code: 200,
      models: [
        {
          provider_model_id: "model-two",
          display_name: "Model Two",
          suggested_api_dialect: "openai_chat",
          owned_by: null,
          lifecycle_state: null,
          metadata: {},
          image_policy: null,
        },
      ],
      truncated: false,
      diagnostics: {},
    });
    expect(await screen.findByText("Model Two")).toBeTruthy();
    expect(screen.getByText("Two catalogue")).toBeTruthy();
    expect(screen.queryByText("Model One")).toBeNull();
    expect(screen.queryByText("Fetching the provider catalogue…")).toBeNull();
  });

  it("ignores an earlier browse of the same provider", async () => {
    const pending: ((value: unknown) => void)[] = [];
    const catalogue = (name: string) => ({
      success: true,
      detail: `${name} catalogue`,
      latency_ms: 1,
      status_code: 200,
      models: [
        {
          provider_model_id: name.toLowerCase(),
          display_name: name,
          suggested_api_dialect: "openai_chat",
          owned_by: null,
          lifecycle_state: null,
          metadata: {},
          image_policy: null,
        },
      ],
      truncated: false,
      diagnostics: {},
    });
    setup({
      providers: [
        provider({
          id: "provider-one",
          display_name: "Provider One",
          provider_type: "openai",
        }),
      ],
      onRequest(path) {
        if (path !== "/providers/provider-one/discover-models")
          return undefined;
        return new Promise((resolve) => pending.push(resolve));
      },
    });
    render(ProviderSettings);
    await screen.findByText("Provider One");
    await fireEvent.click(screen.getByRole("button", { name: /Provider One/ }));
    for (let browse = 0; browse < 2; browse += 1) {
      await fireEvent.click(
        screen.getByRole("button", { name: "Browse models" }),
      );
      await screen.findByText("Fetching the provider catalogue…");
      if (browse === 0)
        await fireEvent.click(
          within(screen.getByRole("dialog")).getAllByRole("button", {
            name: "Close",
          })[0]!,
        );
    }

    pending[0]?.(catalogue("Older"));
    await new Promise((resolve) => setTimeout(resolve, 0));
    await tick();
    expect(screen.queryByText("Older")).toBeNull();
    expect(screen.getByText("Fetching the provider catalogue…")).toBeTruthy();

    pending[1]?.(catalogue("Newer"));
    expect(await screen.findByText("Newer")).toBeTruthy();
    expect(screen.queryByText("Older")).toBeNull();
  });
});

describe("OpenCode Go discovered model dialects", () => {
  async function openDiscoveredOpenCodeModel(model: {
    provider_model_id: string;
    display_name: string;
    suggested_api_dialect: string | null;
  }): Promise<void> {
    const openCode = provider({
      id: "opencode-connection",
      provider_type: "opencode_go",
      display_name: "OpenCode Go",
      base_url: "https://opencode.ai/zen/go/v1",
      auth_strategy: "api_key",
    });
    setup({
      providers: [openCode],
      presets: [],
      onRequest(path, options) {
        if (
          path === "/providers/opencode-connection/discover-models" &&
          options?.method === "POST"
        ) {
          return {
            success: true,
            detail: "fixture",
            latency_ms: 1,
            status_code: 200,
            models: [
              {
                ...model,
                owned_by: null,
                lifecycle_state: null,
                metadata: {},
                image_policy: {
                  allowed_intents: ["native"],
                  default_intent: "native",
                  current_intent: "native",
                  scope: "provider_native",
                  surface: "native",
                  explanation: "Native fixture.",
                },
              },
            ],
            truncated: false,
            diagnostics: {},
          };
        }
        return undefined;
      },
    });
    render(ProviderSettings);
    await screen.findByText("OpenCode Go");
    await fireEvent.click(screen.getByRole("button", { name: /OpenCode Go/ }));
    await fireEvent.click(
      screen.getByRole("button", { name: "Browse models" }),
    );
    await screen.findByText(model.display_name);
    await fireEvent.click(screen.getByRole("button", { name: "Configure" }));
    await waitFor(() =>
      expect(screen.getByText("Create a model revision")).toBeTruthy(),
    );
    await openAdvancedModelDetails();
  }

  it("leaves an unknown discovered model unselected and cannot save it until its dialect is explicit", async () => {
    await openDiscoveredOpenCodeModel({
      provider_model_id: "new-unlisted-model",
      display_name: "Unlisted model",
      suggested_api_dialect: null,
    });

    expect(screen.getByLabelText("API dialect")).toHaveProperty("value", "");
    expect(
      screen.getByText(/did not publish a documented protocol mapping/i),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Create model draft" }),
    ).toHaveProperty("disabled", true);

    await fireEvent.change(screen.getByLabelText("API dialect"), {
      target: { value: "openai_chat" },
    });
    expect(screen.getByLabelText("API dialect")).toHaveProperty(
      "value",
      "openai_chat",
    );
    expect(
      screen.getByRole("button", { name: "Create model draft" }),
    ).toHaveProperty("disabled", false);
  });

  it("keeps an exact documented discovered mapping selected", async () => {
    await openDiscoveredOpenCodeModel({
      provider_model_id: "gpt-5.6-luna",
      display_name: "OpenCode Luna",
      suggested_api_dialect: "openai_responses",
    });

    expect(screen.getByLabelText("API dialect")).toHaveProperty(
      "value",
      "openai_responses",
    );
  });
});

describe("OpenCode Go connection setup", () => {
  it("starts with its editable official Zen Go default", async () => {
    setup();
    render(ProviderSettings);
    await screen.findByText("Vertex connection");
    await fireEvent.click(
      screen.getByRole("button", { name: "Add connection" }),
    );
    await fireEvent.change(screen.getByLabelText("Provider profile"), {
      target: { value: "opencode_go" },
    });

    expect(screen.getByLabelText("Provider base URL")).toHaveProperty(
      "value",
      "https://opencode.ai/zen/go/v1",
    );
    expect(
      screen.getByText(/uses its official Zen Go URL by default/i),
    ).toBeTruthy();
    expect(
      screen.getByText(/choose a dialect explicitly for an unfamiliar ID/i),
    ).toBeTruthy();
  });
});

describe("provider credential replacement", () => {
  it("preserves an API credential exactly instead of silently trimming it", async () => {
    setup({
      providers: [
        {
          ...provider(),
          provider_type: "openai_compatible",
          auth_strategy: "api_key",
        },
      ],
      onRequest(path, options) {
        if (
          path === "/providers/vertex-connection/rotate-credentials" &&
          options?.method === "POST"
        ) {
          return {
            success: true,
            detail: "Replacement credentials were validated.",
          };
        }
        return undefined;
      },
    });
    await openCredentialRotation();
    await fireEvent.input(screen.getByLabelText("Replacement secret"), {
      target: { value: " exact-secret " },
    });
    await submitCredentialRotation();

    await waitFor(() =>
      expect(
        apiMock.mock.calls.find(
          ([path]) =>
            path === "/providers/vertex-connection/rotate-credentials",
        )?.[1]?.json,
      ).toEqual({
        expected_version: 1,
        credentials: { api_key: " exact-secret " },
      }),
    );
  });

  it("uses the provider-specific service-account field and reloads only after a successful validated replacement", async () => {
    setup({
      onRequest(path, options) {
        if (
          path === "/providers/vertex-connection/rotate-credentials" &&
          options?.method === "POST"
        ) {
          return {
            success: true,
            detail: "Replacement credentials were validated.",
          };
        }
        return undefined;
      },
    });
    await openCredentialRotation();

    expect(
      screen.getByText(
        /endpoint, transport, models, roles, workflow assignments, and active setup unchanged until the replacement credential passes/i,
      ),
    ).toBeTruthy();
    expect(
      screen.getByText(/revoke the old key with its external provider/i),
    ).toBeTruthy();

    await fireEvent.input(
      screen.getByLabelText("Replacement service account JSON"),
      {
        target: {
          value: JSON.stringify({
            project_id: "pandary-test",
            client_email: "owner@example.test",
            private_key: "replacement-private-key",
          }),
        },
      },
    );
    await submitCredentialRotation();

    await waitFor(() =>
      expect(
        apiMock.mock.calls.filter(
          ([path, options]) =>
            path === "/providers/vertex-connection/rotate-credentials" &&
            options?.method === "POST",
        ),
      ).toHaveLength(1),
    );
    const rotationCall = apiMock.mock.calls.find(
      ([path]) => path === "/providers/vertex-connection/rotate-credentials",
    );
    expect(rotationCall?.[1]?.json).toEqual({
      expected_version: 1,
      credentials: {
        service_account: {
          project_id: "pandary-test",
          client_email: "owner@example.test",
          private_key: "replacement-private-key",
        },
      },
    });
    expect(notifyMock).toHaveBeenCalledWith(
      "Replacement credentials were validated.",
      "positive",
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(
      apiMock.mock.calls.filter(([path]) => path === "/providers"),
    ).toHaveLength(2);
  });

  it("keeps the write-only form open and does not reload when validation fails", async () => {
    setup({
      onRequest(path, options) {
        if (
          path === "/providers/vertex-connection/rotate-credentials" &&
          options?.method === "POST"
        ) {
          return {
            success: false,
            detail: "Replacement credentials could not be validated.",
          };
        }
        return undefined;
      },
    });
    await openCredentialRotation();
    const replacement = JSON.stringify({
      project_id: "pandary-test",
      private_key: "keep-this-locally",
    });
    const field = screen.getByLabelText("Replacement service account JSON");
    await fireEvent.input(field, { target: { value: replacement } });
    await submitCredentialRotation();

    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Replacement credentials could not be validated.",
        "danger",
      ),
    );
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(field).toHaveProperty("value", replacement);
    expect(
      apiMock.mock.calls.filter(([path]) => path === "/providers"),
    ).toHaveLength(1);
  });
});

describe("provider usage limits", () => {
  it("keeps a provider without limits unlimited when its guardrails are saved", async () => {
    const unlimited = {
      enforcement_mode: "observe" as const,
      requests_per_minute: null,
      tokens_per_minute: null,
      daily_spend_limit_usd: null,
      monthly_spend_limit_usd: null,
      minimum_cost_reservation_usd: "0",
      default_output_token_reservation: 4096,
      media_token_reservation: 1024,
      deny_unpriced_when_capped: true,
    };
    const budget = {
      version: 1,
      policy: unlimited,
      usage: {
        requests_last_minute: 0,
        tokens_last_minute: 0,
        spent_today_usd: "0",
        spent_month_usd: "0",
        remaining_today_usd: null,
        remaining_month_usd: null,
        active_reservations: 0,
        denied_today: 0,
        daily_resets_at: "2026-12-22T00:00:00Z",
        monthly_resets_at: "2027-01-01T00:00:00Z",
        recent_denials: [],
      },
    };
    setup({
      providers: [provider({ budget_policy: unlimited })],
      onRequest(path) {
        if (path === "/providers/vertex-connection/budget") return budget;
        return undefined;
      },
    });
    render(ProviderSettings);
    await screen.findByText("Vertex connection");
    await fireEvent.click(
      screen.getByRole("button", { name: /Vertex connection/ }),
    );
    await fireEvent.click(
      screen.getByRole("button", { name: /Usage & limits/ }),
    );
    const dialog = await screen.findByRole("dialog");
    const form = dialog.querySelector("form");
    if (!form) throw new Error("Budget form is missing");
    await vi.waitFor(() =>
      expect(
        apiMock.mock.calls.some(
          ([path]) => path === "/providers/vertex-connection/budget",
        ),
      ).toBe(true),
    );
    await fireEvent.submit(form);

    await vi.waitFor(() =>
      expect(
        apiMock.mock.calls.some(
          ([, options]) => (options as { method?: string })?.method === "PUT",
        ),
      ).toBe(true),
    );
    const put = apiMock.mock.calls.find(
      ([, options]) => (options as { method?: string })?.method === "PUT",
    );
    const policy = (put?.[1] as { json: { policy: Record<string, unknown> } })
      .json.policy;
    // A null limit means "none"; it must not come back as a cap of 0.
    expect(policy).not.toHaveProperty("daily_spend_limit_usd");
    expect(policy).not.toHaveProperty("monthly_spend_limit_usd");
    expect(policy).not.toHaveProperty("requests_per_minute");
  });
});

describe("Provider lifecycle", () => {
  it("renames, retires and restores a provider", async () => {
    let current = provider({ display_name: "Old name", version: 4 });
    apiMock.mockReset().mockImplementation(async (path: string, request) => {
      if (path === "/providers") return [current];
      if (path === `/providers/${current.id}`)
        return (current = { ...current, ...request.json, version: 5 });
      if (path === `/providers/${current.id}/retire`)
        return (current = { ...current, lifecycle_state: "retired" });
      if (path === `/providers/${current.id}/restore`)
        return (current = { ...current, lifecycle_state: "draft" });
      return [];
    });
    render(ProviderSettings);
    await fireEvent.click(
      await screen.findByRole("button", { name: /Old name/ }),
    );
    await fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.queryByLabelText(/Address/)).toBeNull();
    await fireEvent.input(screen.getByLabelText("Name"), {
      target: { value: "Work account" },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByRole("button", { name: /Work account/ });
    expect(apiMock).toHaveBeenCalledWith(`/providers/${current.id}`, {
      method: "PATCH",
      json: { expected_version: 4, display_name: "Work account" },
    });

    await fireEvent.click(screen.getByRole("button", { name: "Retire" }));
    await waitFor(() => expect(confirmation.current).not.toBeNull());
    confirmation.current?.resolve(true);
    confirmation.current = null;
    await screen.findByText("No model provider yet");
    await fireEvent.click(
      screen.getByRole("button", { name: "Restore Work account" }),
    );
    await screen.findByText(/draft/);
  });

  it("asks for the key again when the address of a provider changes", async () => {
    const saved = provider({
      display_name: "Home server",
      auth_strategy: "api_key",
      provider_type: "openai_compatible",
      base_url: "https://models.example.test/v1",
      lifecycle_state: "draft",
      credential_present: true,
      version: 2,
    });
    apiMock.mockReset().mockImplementation(async (path: string) => {
      if (path === "/providers") return [saved];
      return path === `/providers/${saved.id}` ? saved : [];
    });
    render(ProviderSettings);
    await fireEvent.click(
      await screen.findByRole("button", { name: /Home server/ }),
    );
    await fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const address = screen.getByLabelText(/Address/);
    await fireEvent.input(address, {
      target: { value: "https://models.example.test/v2" },
    });
    expect(screen.queryByLabelText(/^Key/)).toBeNull();
    await fireEvent.input(address, {
      target: { value: "https://other.example.test/v1" },
    });
    await fireEvent.input(screen.getByLabelText(/^Key/), {
      target: { value: "typed-again" },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(`/providers/${saved.id}`, {
        method: "PATCH",
        json: {
          expected_version: 2,
          base_url: "https://other.example.test/v1",
          credentials: { api_key: "typed-again" },
        },
      }),
    );
  });
});
