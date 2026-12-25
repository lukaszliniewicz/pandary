// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { tick } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  Capability,
  ModelEndpoint,
  ModelRole,
  ProcessingProfile,
  TaskContract,
} from "$lib/api/types";
import ProcessingSettings from "./ProcessingSettings.svelte";

const { apiMock, newUuidMock, notifyMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  newUuidMock: vi.fn(),
  notifyMock: vi.fn(),
}));

vi.mock("$lib/api/client", () => ({ api: apiMock }));
vi.mock("$lib/browserCrypto", () => ({ newUuid: newUuidMock }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));

function capability(key: string, effective_value: unknown): Capability {
  return {
    id: `capability-${key}`,
    key,
    declared_value: effective_value,
    observed_value: effective_value,
    effective_value,
    administrator_override: false,
    test_status: "passed",
    last_verified_at: null,
    test_detail: {},
  };
}

function endpoint(overrides: Partial<ModelEndpoint> = {}): ModelEndpoint {
  return {
    id: "generation-a",
    version: 1,
    connection_id: "provider-1",
    provider_model_id: "gemini-test",
    display_alias: "Generation A",
    revision: 1,
    api_dialect: "vertex_generate_content",
    lifecycle_state: "active",
    context_limit: null,
    output_limit: null,
    pricing: {},
    rate_limits: {},
    reasoning_mapping: {},
    default_parameters: {},
    capabilities: [
      capability("input.image", true),
      capability("input.text", true),
      capability("input.audio", true),
      capability("output.structured", true),
      capability("output.text", true),
    ],
    activated_at: null,
    retired_at: null,
    created_at: "2026-08-11T00:00:00Z",
    updated_at: "2026-08-11T00:00:00Z",
    ...overrides,
  };
}

function task(
  key: string,
  display_name: string,
  capability_requirements: Record<string, unknown>,
): TaskContract {
  return {
    id: `task-${key}`,
    key,
    revision: 1,
    display_name,
    capability_requirements,
    privacy_class: "private",
  };
}

function quickDigest(
  primary_endpoint_id = "generation-a",
  fallback_endpoint_ids: string[] = [],
): ModelRole {
  return {
    id: "quick-role",
    key: "quick_digest",
    display_name: "Quick digest",
    description: "Quick capture processing",
    revisions: [
      {
        id: "quick-revision-a",
        revision: 1,
        primary_endpoint_id,
        fallback_endpoint_ids,
        lifecycle_state: "active",
        activated_at: null,
        retired_at: null,
        created_at: "2026-08-11T00:00:00Z",
      },
    ],
  };
}

function createdProfile(): ProcessingProfile {
  return {
    id: "profile-1",
    key: "fast-capture",
    display_name: "Fast capture",
    description: "A quick multimodal digest with attributable proposals.",
    is_capture_default: false,
    revisions: [
      {
        id: "profile-revision-1",
        revision: 1,
        execution_policy: "unified",
        decomposition_policy: "suggest",
        lifecycle_state: "draft",
        resource_policy: {},
        stages: [],
        activated_at: null,
        retired_at: null,
        created_at: "2026-08-11T00:00:00Z",
      },
    ],
  };
}

function activeProfile(): ProcessingProfile {
  return {
    id: "profile-1",
    key: "forensic-capture",
    display_name: "Forensic capture",
    description: "Keep every expert workflow detail.",
    is_capture_default: false,
    revisions: [
      {
        id: "profile-revision-active",
        revision: 4,
        execution_policy: "decomposed",
        decomposition_policy: "suggest",
        lifecycle_state: "active",
        resource_policy: {
          queue_priority: 7,
          max_concurrent_runs: 3,
          lanes: { visual: "reserved" },
        },
        stages: [
          {
            id: "stage-recognize",
            key: "recognize",
            position: 0,
            role_revision_id: "quick-revision-a",
            task_contracts: [
              task("visual", "Visual identification", {
                all_of: { "output.structured": true },
              }),
              task("text", "Attribute extraction", {
                all_of: { "output.text": true },
              }),
            ],
            tool_policy_revision_id: "tool-policy-7",
            reasoning_preset: "deep",
            prompt_revision: "prompt-9",
            schema_revision: "schema-5",
            timeout_seconds: 240,
            maximum_attempts: 4,
            stage_policy: {
              require_reasoning_control: true,
              output_limit: 3,
            },
          },
          {
            id: "stage-confirm",
            key: "confirm",
            position: 1,
            role_revision_id: "quick-revision-a",
            task_contracts: [
              task("summary", "Structured summary", {
                all_of: { "output.structured": true },
              }),
            ],
            tool_policy_revision_id: null,
            reasoning_preset: "careful",
            prompt_revision: "prompt-10",
            schema_revision: "schema-6",
            timeout_seconds: 300,
            maximum_attempts: 2,
            stage_policy: { require_citation: true },
          },
        ],
        activated_at: "2026-08-11T00:00:00Z",
        retired_at: null,
        created_at: "2026-08-10T00:00:00Z",
      },
    ],
  };
}

interface SetupOptions {
  models?: ModelEndpoint[];
  roles?: ModelRole[];
  tasks?: TaskContract[];
  profiles?: ProcessingProfile[];
  profileLoads?: ProcessingProfile[][];
  onRequest?: (
    path: string,
    options?: { method?: string; json?: unknown },
  ) => unknown;
}

function setup({
  models = [endpoint()],
  roles = [quickDigest()],
  tasks = [],
  profiles = [],
  profileLoads,
  onRequest,
}: SetupOptions = {}): void {
  let profileLoadIndex = 0;
  apiMock.mockImplementation(
    async (path: string, options?: { method?: string; json?: unknown }) => {
      const response = onRequest?.(path, options);
      if (response !== undefined) return response;
      if (path === "/model-roles") return roles;
      if (path === "/models") return models;
      if (path === "/task-contracts") return tasks;
      if (path === "/processing-profiles") {
        if (options?.method === "POST") return createdProfile();
        const loadedProfiles =
          profileLoads?.[
            Math.min(profileLoadIndex, (profileLoads.length || 1) - 1)
          ];
        profileLoadIndex += 1;
        return loadedProfiles ?? profiles;
      }
      if (path === "/tool-policies") return [];
      if (
        path ===
        "/processing-profiles/profile-1/revisions/profile-revision-1/test"
      )
        return { valid: true, issues: [] };
      if (
        path ===
        "/processing-profiles/profile-1/revisions/profile-revision-1/activate"
      )
        return { lifecycle_state: "active" };
      throw new Error(`Unexpected API request: ${path}`);
    },
  );
}

/** Opens the single Add menu and picks one kind of processing. */
async function chooseProcessing(label: string): Promise<void> {
  await fireEvent.click(screen.getByRole("button", { name: "Add processing" }));
  await fireEvent.click(
    await screen.findByRole("menuitem", { name: new RegExp(`^${label}`) }),
  );
}

async function openGuidedSetup(): Promise<void> {
  render(ProcessingSettings);
  await screen.findByText("No processing profile yet");
  await chooseProcessing("Connected model");
  await screen.findByRole("dialog", { name: "Set up Unified processing" });
}

async function submitGuided(): Promise<void> {
  const button = screen.getByRole("button", {
    name: "Save, test, and activate",
  });
  const form = button.closest("form");
  if (!form) throw new Error("Guided setup form is missing");
  await fireEvent.submit(form);
}

beforeEach(() => {
  let nextUuid = 0;
  apiMock.mockReset();
  newUuidMock.mockReset();
  newUuidMock.mockImplementation(() => `generated-id-${++nextUuid}`);
  notifyMock.mockReset();
});

afterEach(() => cleanup());

describe("guided Unified processing setup", () => {
  it("links directly to model settings when no generation model is active", async () => {
    setup({ models: [], roles: [], tasks: [] });
    render(ProcessingSettings);

    expect(await screen.findByText("No active generation model")).toBeTruthy();
    expect(
      screen
        .getByRole("link", { name: "Open model settings" })
        .getAttribute("href"),
    ).toBe("/settings?tab=Models");

    await chooseProcessing("Connected model");
    const modelLinks = await screen.findAllByRole("link", {
      name: "Open model settings",
    });
    expect(modelLinks).toHaveLength(2);
    expect(modelLinks[1]?.getAttribute("href")).toBe("/settings?tab=Models");
  });

  it("identifies the capture default and lets an active non-default profile take over", async () => {
    const currentDefault = {
      ...activeProfile(),
      id: "profile-default",
      display_name: "Current capture profile",
      is_capture_default: true,
    };
    const replacement = activeProfile();
    setup({
      profiles: [currentDefault, replacement],
      onRequest(path, options) {
        if (
          path === "/processing-profiles/profile-1/capture-default" &&
          options?.method === "POST"
        ) {
          return { ...replacement, is_capture_default: true };
        }
        return undefined;
      },
    });

    render(ProcessingSettings);

    await screen.findByText("Used for capture");
    const action = screen.getByRole("button", { name: "Use for capture" });
    await fireEvent.click(action);
    await waitFor(() =>
      expect(
        apiMock.mock.calls.some(
          ([path, options]) =>
            path === "/processing-profiles/profile-1/capture-default" &&
            options?.method === "POST",
        ),
      ).toBe(true),
    );
  });

  it("keeps embedding-only endpoints out of the Unified model selector", async () => {
    setup({
      models: [
        endpoint({ display_alias: "Generation model" }),
        endpoint({
          id: "embedding-only",
          display_alias: "Embedding only",
          api_dialect: "openai_embeddings",
          capabilities: [capability("embedding.text", true)],
        }),
      ],
      tasks: [
        task("visual", "Visual identification", {
          all_of: { "input.image": true, "output.structured": true },
        }),
      ],
    });

    await openGuidedSetup();

    expect(
      screen.getByRole("option", { name: /Generation model/ }),
    ).toBeTruthy();
    expect(screen.queryByRole("option", { name: /Embedding only/ })).toBeNull();
  });

  it("submits every compatible non-embedding task in exactly one Unified stage and reuses an exact Quick digest assignment", async () => {
    const tasks = [
      task("visual", "Visual identification", {
        all_of: { "input.image": true, "output.structured": true },
      }),
      task("text", "Attribute extraction", {
        any_of: [{ "output.text": true }, { "output.structured": true }],
      }),
      task("long-output", "Detailed description", {
        all_of: { "output.tokens": { minimum: 256 } },
      }),
      task("json", "Structured summary", {
        all_of: { "output.formats": { contains: "json" } },
      }),
      task("format-choice", "Readable response", {
        all_of: { "output.formats": { contains_any: ["markdown", "plain"] } },
      }),
      task("embedding", "Text embedding", {
        all_of: { "embedding.text": true },
      }),
    ];
    setup({
      models: [
        endpoint({
          capabilities: [
            capability("input.image", true),
            capability("output.structured", true),
            capability("output.text", true),
            capability("output.tokens", 512),
            capability("output.formats", ["json", "markdown"]),
          ],
        }),
      ],
      tasks,
    });

    await openGuidedSetup();
    await submitGuided();

    await waitFor(() => {
      const request = apiMock.mock.calls.find(
        ([path, options]) =>
          path === "/processing-profiles" && options?.method === "POST",
      );
      expect(request).toBeTruthy();
    });
    const [, request] = apiMock.mock.calls.find(
      ([path, options]) =>
        path === "/processing-profiles" && options?.method === "POST",
    ) as [string, { json: Record<string, unknown> }];
    expect(request.json.execution_policy).toBe("unified");
    expect(request.json.stages).toHaveLength(1);
    expect(
      (request.json.stages as Array<{ task_contract_keys: string[] }>)[0]
        .task_contract_keys,
    ).toEqual(["visual", "text", "long-output", "json", "format-choice"]);
    expect(
      apiMock.mock.calls.some(
        ([path, options]) =>
          path === "/model-roles/quick-role/revisions" &&
          options?.method === "POST",
      ),
    ).toBe(false);
  });

  it("blocks profile creation until unavailable outcomes are explicitly omitted", async () => {
    setup({
      models: [
        endpoint({
          capabilities: [
            capability("input.image", true),
            capability("output.structured", true),
          ],
        }),
      ],
      tasks: [
        task("visual", "Visual identification", {
          all_of: { "input.image": true, "output.structured": true },
        }),
        task("audio", "Audio transcription", {
          all_of: { "input.audio": true, "output.text": true },
        }),
        task("malformed-all", "Malformed all outcomes", {
          all_of: ["output.structured"],
        }),
        task("malformed-any", "Malformed any outcomes", {
          any_of: { "output.structured": true },
        }),
      ],
    });

    await openGuidedSetup();
    expect(
      screen.getByText("Some outcomes are unavailable with this model"),
    ).toBeTruthy();
    expect(screen.getByText(/Malformed all outcomes/)).toBeTruthy();
    expect(screen.getByText(/Malformed any outcomes/)).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Save, test, and activate" }),
    ).toHaveProperty("disabled", true);

    await submitGuided();
    expect(
      apiMock.mock.calls.some(
        ([path, options]) =>
          path === "/processing-profiles" && options?.method === "POST",
      ),
    ).toBe(false);

    await fireEvent.click(
      screen.getByRole("checkbox", {
        name: /Continue without unavailable outcomes/,
      }),
    );
    await tick();
    expect(
      screen.getByRole("button", { name: "Save, test, and activate" }),
    ).toHaveProperty("disabled", false);
    await submitGuided();

    await waitFor(() =>
      expect(
        apiMock.mock.calls.some(
          ([path, options]) =>
            path === "/processing-profiles" && options?.method === "POST",
        ),
      ).toBe(true),
    );
    const [, request] = apiMock.mock.calls.find(
      ([path, options]) =>
        path === "/processing-profiles" && options?.method === "POST",
    ) as [
      string,
      { json: { stages: Array<{ task_contract_keys: string[] }> } },
    ];
    expect(request.json.stages).toHaveLength(1);
    expect(request.json.stages[0].task_contract_keys).toEqual(["visual"]);
  });

  it("persists an explicit off policy without implying an automatic split", async () => {
    setup({
      tasks: [
        task("visual", "Visual identification", {
          all_of: { "output.structured": true },
        }),
      ],
    });

    await openGuidedSetup();
    expect(
      screen.getByText(/Pandary\s+never splits records automatically\./),
    ).toBeTruthy();
    const off = screen.getByRole("radio", { name: /^Off/ });
    (off as HTMLInputElement).focus();
    expect(document.activeElement).toBe(off);
    await fireEvent.click(off);
    await submitGuided();

    await waitFor(() =>
      expect(
        apiMock.mock.calls.some(
          ([path, options]) =>
            path === "/processing-profiles" && options?.method === "POST",
        ),
      ).toBe(true),
    );
    const [, request] = apiMock.mock.calls.find(
      ([path, options]) =>
        path === "/processing-profiles" && options?.method === "POST",
    ) as [string, { json: { decomposition_policy: string } }];
    expect(request.json.decomposition_policy).toBe("off");
  });

  it("creates a no-fallback Quick digest successor when the selected primary has an active fallback", async () => {
    setup({
      models: [
        endpoint(),
        endpoint({ id: "generation-b", display_alias: "Generation B" }),
      ],
      roles: [quickDigest("generation-a", ["generation-b"])],
      onRequest(path, options) {
        if (
          path === "/model-roles/quick-role/revisions" &&
          options?.method === "POST"
        ) {
          return {
            id: "quick-revision-no-fallback",
            revision: 2,
            primary_endpoint_id: "generation-a",
            fallback_endpoint_ids: [],
            lifecycle_state: "tested",
            activated_at: null,
            retired_at: null,
            created_at: "2026-08-11T00:00:00Z",
          };
        }
        if (
          path ===
          "/model-roles/quick-role/revisions/quick-revision-no-fallback/activate"
        ) {
          return { lifecycle_state: "active" };
        }
        return undefined;
      },
      tasks: [
        task("visual", "Visual identification", {
          all_of: { "output.structured": true },
        }),
      ],
    });

    await openGuidedSetup();
    await submitGuided();

    await waitFor(() => {
      expect(
        apiMock.mock.calls.some(
          ([path, options]) =>
            path === "/processing-profiles" && options?.method === "POST",
        ),
      ).toBe(true);
    });
    const revisionRequest = apiMock.mock.calls.find(
      ([path, options]) =>
        path === "/model-roles/quick-role/revisions" &&
        options?.method === "POST",
    ) as [
      string,
      {
        json: {
          primary_endpoint_id: string;
          fallback_endpoint_ids: string[];
        };
      },
    ];
    expect(revisionRequest[1].json).toEqual({
      primary_endpoint_id: "generation-a",
      fallback_endpoint_ids: [],
    });
    expect(
      apiMock.mock.calls.some(
        ([path]) =>
          path ===
          "/model-roles/quick-role/revisions/quick-revision-no-fallback/activate",
      ),
    ).toBe(true);
  });

  it("creates a passive profile without a model or role", async () => {
    setup({
      models: [],
      roles: [],
      tasks: [task("visual", "Visual identification", {})],
    });
    render(ProcessingSettings);
    await screen.findByText("No processing profile yet");
    await chooseProcessing("Passive processing");
    expect(
      (screen.getByLabelText("Processing mode") as HTMLSelectElement).value,
    ).toBe("passive");
    expect(
      (screen.getByLabelText("Active role assignment") as HTMLSelectElement)
        .disabled,
    ).toBe(true);
    const selectedTask = screen.getByRole("checkbox", {
      name: /Visual identification/,
    }) as HTMLInputElement;
    if (!selectedTask.checked) await fireEvent.click(selectedTask);
    const form = screen.getByLabelText("Processing mode").closest("form");
    await fireEvent.submit(form!);
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/processing-profiles",
        expect.objectContaining({
          method: "POST",
          json: expect.objectContaining({
            execution_mode: "passive",
            stages: expect.arrayContaining([
              expect.objectContaining({
                role_revision_id: null,
                task_contract_keys: ["visual"],
              }),
            ]),
          }),
        }),
      ),
    );
  });

  it("reveals decomposed, adaptive, and manual stage controls only after choosing Advanced", async () => {
    setup({
      tasks: [
        task("visual", "Visual identification", {
          all_of: { "output.structured": true },
        }),
      ],
    });
    render(ProcessingSettings);
    await screen.findByText("No processing profile yet");

    expect(screen.queryByText("Role assignments")).toBeNull();
    await fireEvent.click(
      screen.getByRole("button", { name: "Advanced processing" }),
    );
    expect(screen.getByText("Role assignments")).toBeTruthy();
    await fireEvent.click(
      screen.getByRole("button", { name: "Configure advanced workflow" }),
    );

    expect(screen.getByText("Decomposed")).toBeTruthy();
    expect(screen.getByText("Adaptive")).toBeTruthy();
    expect(screen.getByText("Tasks combined in this call")).toBeTruthy();
    expect(
      screen.getByRole("checkbox", { name: /Visual identification/ }),
    ).toBeTruthy();
  });

  it("creates and activates a new Quick digest revision before creating a profile for a different endpoint", async () => {
    setup({
      models: [
        endpoint(),
        endpoint({ id: "generation-b", display_alias: "Generation B" }),
      ],
      onRequest(path, options) {
        if (
          path === "/model-roles/quick-role/revisions" &&
          options?.method === "POST"
        ) {
          return {
            id: "quick-revision-b",
            revision: 2,
            primary_endpoint_id: "generation-b",
            fallback_endpoint_ids: [],
            lifecycle_state: "tested",
            activated_at: null,
            retired_at: null,
            created_at: "2026-08-11T00:00:00Z",
          };
        }
        if (
          path === "/model-roles/quick-role/revisions/quick-revision-b/activate"
        )
          return { lifecycle_state: "active" };
        return undefined;
      },
      tasks: [
        task("visual", "Visual identification", {
          all_of: { "output.structured": true },
        }),
      ],
    });

    await openGuidedSetup();
    await fireEvent.change(
      screen.getByRole("combobox", { name: "Generation model" }),
      {
        target: { value: "generation-b" },
      },
    );
    await tick();
    await submitGuided();

    await waitFor(() => {
      expect(
        apiMock.mock.calls.some(
          ([path, options]) =>
            path === "/processing-profiles" && options?.method === "POST",
        ),
      ).toBe(true);
    });
    const createRoleIndex = apiMock.mock.calls.findIndex(
      ([path, options]) =>
        path === "/model-roles/quick-role/revisions" &&
        options?.method === "POST",
    );
    const activateRoleIndex = apiMock.mock.calls.findIndex(
      ([path]) =>
        path === "/model-roles/quick-role/revisions/quick-revision-b/activate",
    );
    const createProfileIndex = apiMock.mock.calls.findIndex(
      ([path, options]) =>
        path === "/processing-profiles" && options?.method === "POST",
    );
    expect(createRoleIndex).toBeGreaterThan(-1);
    expect(activateRoleIndex).toBeGreaterThan(createRoleIndex);
    expect(createProfileIndex).toBeGreaterThan(activateRoleIndex);
    const [, request] = apiMock.mock.calls[createProfileIndex] as [
      string,
      { json: { stages: Array<{ role_revision_id: string }> } },
    ];
    expect(request.json.stages[0].role_revision_id).toBe("quick-revision-b");
  });

  it("keeps a server-invalid profile draft visible with actionable detail and never activates it", async () => {
    setup({
      tasks: [
        task("visual", "Visual identification", {
          all_of: { "output.structured": true },
        }),
      ],
      onRequest(path) {
        if (path === "/processing-profiles/profile-1/revisions")
          return { id: "profile-revision-2" };
        if (
          path ===
          "/processing-profiles/profile-1/revisions/profile-revision-2/test"
        )
          return { valid: false, issues: [{ detail: "Still incompatible." }] };
        if (
          path ===
          "/processing-profiles/profile-1/revisions/profile-revision-1/test"
        ) {
          return {
            valid: false,
            issues: [
              {
                detail:
                  "Requires output.structured=True after the server rechecked this draft.",
              },
            ],
          };
        }
        return undefined;
      },
    });

    await openGuidedSetup();
    await submitGuided();

    expect(
      await screen.findByText("Profile draft needs attention"),
    ).toBeTruthy();
    expect(
      screen.getByText(
        "Requires output.structured=True after the server rechecked this draft.",
      ),
    ).toBeTruthy();
    expect(
      screen.getByText(
        /Update the setup or choose another model, then try again\. The draft was not activated; saving again revises it\./,
      ),
    ).toBeTruthy();
    expect(notifyMock).toHaveBeenCalledWith(
      expect.stringContaining(
        "Requires output.structured=True after the server rechecked this draft.",
      ),
      "warning",
      8_000,
    );
    expect(
      apiMock.mock.calls.some(
        ([path]) =>
          path ===
          "/processing-profiles/profile-1/revisions/profile-revision-1/activate",
      ),
    ).toBe(false);

    // Saving again revises the draft rather than creating the same key twice (C47-F02).
    await submitGuided();
    await vi.waitFor(() =>
      expect(
        apiMock.mock.calls.some(
          ([path]) => path === "/processing-profiles/profile-1/revisions",
        ),
      ).toBe(true),
    );
    expect(
      apiMock.mock.calls.filter(
        ([path, options]) =>
          path === "/processing-profiles" && options?.method === "POST",
      ),
    ).toHaveLength(1);
  });
});

describe("processing profile successors", () => {
  it("offers an ordinary active-profile action and saves an exact draft successor without changing the active revision", async () => {
    const active = activeProfile();
    const successor = {
      ...active.revisions[0],
      id: "profile-revision-draft",
      revision: 5,
      lifecycle_state: "draft",
      activated_at: null,
    };
    setup({
      profiles: [active],
      profileLoads: [
        [active],
        [{ ...active, revisions: [successor, ...active.revisions] }],
      ],
      tasks: active.revisions[0].stages.flatMap(
        (stage) => stage.task_contracts,
      ),
      onRequest(path, options) {
        if (
          path === "/processing-profiles/profile-1/revisions" &&
          options?.method === "POST"
        ) {
          return successor;
        }
        return undefined;
      },
    });

    render(ProcessingSettings);
    await screen.findByText("Forensic capture");
    await fireEvent.click(
      screen.getByRole("button", { name: "Edit as successor" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Edit processing successor",
    });

    expect(screen.getByLabelText("Stable key")).toHaveProperty(
      "value",
      active.key,
    );
    expect(screen.getByLabelText("Stable key")).toHaveProperty(
      "disabled",
      true,
    );
    expect(screen.getByLabelText("Display name")).toHaveProperty(
      "value",
      active.display_name,
    );
    expect(screen.getByLabelText("Description")).toHaveProperty(
      "value",
      active.description,
    );
    expect(screen.getByLabelText("Description")).toHaveProperty(
      "disabled",
      true,
    );
    expect(dialog.textContent?.replace(/\s+/g, " ")).toContain(
      "the current active revision is unchanged. Test the draft next, then Activate it.",
    );

    const saveButton = screen.getByRole("button", {
      name: "Save successor draft",
    });
    const form = saveButton.closest("form");
    if (!form) throw new Error("Successor form is missing");
    await fireEvent.submit(form);

    await waitFor(() => {
      expect(
        apiMock.mock.calls.some(
          ([path, options]) =>
            path === "/processing-profiles/profile-1/revisions" &&
            options?.method === "POST",
        ),
      ).toBe(true);
    });
    const [, request] = apiMock.mock.calls.find(
      ([path, options]) =>
        path === "/processing-profiles/profile-1/revisions" &&
        options?.method === "POST",
    ) as [string, { json: Record<string, unknown> }];
    expect(request.json).toEqual({
      execution_mode: "provider",
      execution_policy: active.revisions[0].execution_policy,
      decomposition_policy: active.revisions[0].decomposition_policy,
      document_support: true,
      resource_policy: active.revisions[0].resource_policy,
      stages: [
        {
          id: "generated-id-1",
          stable_key: "recognize",
          role_revision_id: "quick-revision-a",
          task_contract_keys: ["visual", "text"],
          tool_policy_revision_id: "tool-policy-7",
          reasoning_preset: "deep",
          prompt_revision: "prompt-9",
          schema_revision: "schema-5",
          timeout_seconds: 240,
          maximum_attempts: 4,
          stage_policy: {
            require_reasoning_control: true,
            output_limit: 3,
          },
        },
        {
          id: "generated-id-2",
          stable_key: "confirm",
          role_revision_id: "quick-revision-a",
          task_contract_keys: ["summary"],
          tool_policy_revision_id: null,
          reasoning_preset: "careful",
          prompt_revision: "prompt-10",
          schema_revision: "schema-6",
          timeout_seconds: 300,
          maximum_attempts: 2,
          stage_policy: { require_citation: true },
        },
      ],
    });
    expect(
      apiMock.mock.calls.some(([path]) =>
        /\/processing-profiles(?:\/[^/]+)?(?:\/revisions\/[^/]+)?\/(?:test|activate|retire)$/.test(
          String(path),
        ),
      ),
    ).toBe(false);
    expect(
      apiMock.mock.calls.some(
        ([path, options]) =>
          path === "/processing-profiles" && options?.method === "POST",
      ),
    ).toBe(false);
    expect(
      apiMock.mock.calls.some(([, options]) => options?.method === "PUT"),
    ).toBe(false);
    expect(notifyMock).toHaveBeenCalledWith(
      "Successor draft saved. The current active revision is unchanged. Test the draft next, then Activate it.",
      "positive",
    );
    await waitFor(() =>
      expect(
        apiMock.mock.calls.filter(([path]) => path === "/processing-profiles"),
      ).toHaveLength(2),
    );
    expect(screen.getByText("active v4")).toBeTruthy();
  });

  it("keeps document support disabled when saving a successor of a documents-off revision", async () => {
    const active = activeProfile();
    active.revisions[0].resource_policy = {
      ...active.revisions[0].resource_policy,
      document_support: false,
    };
    const successor = {
      ...active.revisions[0],
      id: "profile-revision-draft",
      revision: 5,
      lifecycle_state: "draft",
      activated_at: null,
    };
    let payload: Record<string, unknown> | undefined;
    setup({
      profiles: [active],
      tasks: active.revisions[0].stages.flatMap(
        (stage) => stage.task_contracts,
      ),
      onRequest(path, options) {
        if (
          path === "/processing-profiles/profile-1/revisions" &&
          options?.method === "POST"
        ) {
          payload = options.json as Record<string, unknown>;
          return successor;
        }
        return undefined;
      },
    });

    render(ProcessingSettings);
    await screen.findByText("Forensic capture");
    await fireEvent.click(
      screen.getByRole("button", { name: "Edit as successor" }),
    );
    await screen.findByRole("dialog", { name: "Edit processing successor" });
    const saveButton = screen.getByRole("button", {
      name: "Save successor draft",
    });
    const form = saveButton.closest("form");
    if (!form) throw new Error("Successor form is missing");
    await fireEvent.submit(form);

    await waitFor(() => expect(payload).toBeTruthy());
    expect(payload).toMatchObject({
      document_support: false,
      resource_policy: expect.objectContaining({ document_support: false }),
    });
  });

  it("previews a tested profile activation until confirmation, then posts the exact endpoint once", async () => {
    const current = activeProfile();
    const target = {
      ...current.revisions[0],
      id: "profile-revision-tested",
      revision: 5,
      lifecycle_state: "tested",
      activated_at: null,
    };
    const profile = { ...current, revisions: [target, ...current.revisions] };
    setup({
      models: [endpoint({ pricing: { input_usd_per_million: 1.25 } })],
      profiles: [profile],
      tasks: target.stages.flatMap((stage) => stage.task_contracts),
      onRequest(path, options) {
        if (
          path ===
            "/processing-profiles/profile-1/revisions/profile-revision-tested/activate" &&
          options?.method === "POST"
        ) {
          return { ...target, lifecycle_state: "active" };
        }
        return undefined;
      },
    });

    render(ProcessingSettings);
    await screen.findByText("Forensic capture");
    await fireEvent.click(
      screen.getByRole("button", { name: "Advanced processing" }),
    );
    await fireEvent.click(
      screen.getByRole("button", { name: /Forensic capture/ }),
    );
    const revision = screen.getByText("Revision 5").closest("article");
    const activate = revision?.querySelector<HTMLButtonElement>("button");
    if (!activate) throw new Error("Tested profile Activate button is missing");
    await fireEvent.click(activate);

    expect(
      await screen.findByText("Activate processing revision"),
    ).toBeTruthy();
    const previewText = screen
      .getByText("Activate processing revision")
      .closest(".modal")
      ?.textContent?.replace(/\s+/g, " ");
    expect(previewText).toContain("Forensic capture v5 · tested");
    expect(previewText).toContain("Forensic capture v4");
    expect(previewText).toMatch(/Target execution policy\s*decomposed/);
    expect(previewText).toContain(
      "recognize · Visual identification + Attribute extraction · Quick digest → Generation A",
    );
    expect(previewText).toContain("Generation A · input_usd_per_million: 1.25");
    expect(previewText).toContain(
      "new runs. Existing runs remain pinned to their current revision.",
    );
    expect(
      apiMock.mock.calls.some(
        ([path]) =>
          path ===
          "/processing-profiles/profile-1/revisions/profile-revision-tested/activate",
      ),
    ).toBe(false);

    await fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(
      apiMock.mock.calls.some(
        ([path]) =>
          path ===
          "/processing-profiles/profile-1/revisions/profile-revision-tested/activate",
      ),
    ).toBe(false);

    await fireEvent.click(activate);
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm activation" }),
    );
    await waitFor(() =>
      expect(
        apiMock.mock.calls.filter(
          ([path, options]) =>
            path ===
              "/processing-profiles/profile-1/revisions/profile-revision-tested/activate" &&
            options?.method === "POST",
        ),
      ).toHaveLength(1),
    );
    expect(
      apiMock.mock.calls.some(([, options]) => options?.method === "PUT"),
    ).toBe(false);
  });

  it("restores a retired revision through the existing Advanced successor editor only", async () => {
    const active = activeProfile();
    const retired = {
      ...active.revisions[0],
      id: "profile-revision-retired",
      revision: 3,
      lifecycle_state: "retired",
      retired_at: "2026-08-11T01:00:00Z",
    };
    const profile = { ...active, revisions: [retired, ...active.revisions] };
    setup({
      profiles: [profile],
      tasks: retired.stages.flatMap((stage) => stage.task_contracts),
      onRequest(path, options) {
        if (
          path === "/processing-profiles/profile-1/revisions" &&
          options?.method === "POST"
        ) {
          return {
            ...retired,
            id: "profile-revision-restored",
            revision: 5,
            lifecycle_state: "draft",
          };
        }
        return undefined;
      },
    });

    render(ProcessingSettings);
    await screen.findByText("Forensic capture");
    await fireEvent.click(
      screen.getByRole("button", { name: "Advanced processing" }),
    );
    await fireEvent.click(
      screen.getByRole("button", { name: /Forensic capture/ }),
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Restore as successor" }),
    );
    expect(screen.getByText("Restore as a new draft successor")).toBeTruthy();
    expect(
      screen.getByText(
        /This restore creates a new draft from the retired revision's persisted execution and stage fields\. The active revision remains unchanged\./,
      ),
    ).toBeTruthy();

    const save = screen.getByRole("button", { name: "Save successor draft" });
    const form = save.closest("form");
    if (!form) throw new Error("Restore successor form is missing");
    await fireEvent.submit(form);

    const [, request] = apiMock.mock.calls.find(
      ([path, options]) =>
        path === "/processing-profiles/profile-1/revisions" &&
        options?.method === "POST",
    ) as [string, { json: Record<string, unknown> }];
    expect(request.json).toEqual({
      execution_mode: "provider",
      execution_policy: retired.execution_policy,
      decomposition_policy: retired.decomposition_policy,
      document_support: true,
      resource_policy: retired.resource_policy,
      stages: [
        {
          id: "generated-id-1",
          stable_key: "recognize",
          role_revision_id: "quick-revision-a",
          task_contract_keys: ["visual", "text"],
          tool_policy_revision_id: "tool-policy-7",
          reasoning_preset: "deep",
          prompt_revision: "prompt-9",
          schema_revision: "schema-5",
          timeout_seconds: 240,
          maximum_attempts: 4,
          stage_policy: {
            require_reasoning_control: true,
            output_limit: 3,
          },
        },
        {
          id: "generated-id-2",
          stable_key: "confirm",
          role_revision_id: "quick-revision-a",
          task_contract_keys: ["summary"],
          tool_policy_revision_id: null,
          reasoning_preset: "careful",
          prompt_revision: "prompt-10",
          schema_revision: "schema-6",
          timeout_seconds: 300,
          maximum_attempts: 2,
          stage_policy: { require_citation: true },
        },
      ],
    });
    expect(
      apiMock.mock.calls.some(
        ([path]) =>
          path ===
            "/processing-profiles/profile-1/revisions/profile-revision-retired/activate" ||
          path ===
            "/processing-profiles/profile-1/revisions/profile-revision-retired/retire",
      ),
    ).toBe(false);
    expect(
      apiMock.mock.calls.some(
        ([path, options]) =>
          path === "/processing-profiles" && options?.method === "POST",
      ),
    ).toBe(false);
    expect(
      apiMock.mock.calls.some(([, options]) => options?.method === "PUT"),
    ).toBe(false);
  });
});

describe("processing successor draft ownership", () => {
  it("keeps edited values and stage identities after a failed save, then retries the same draft", async () => {
    const active = activeProfile();
    const requests: unknown[] = [];
    setup({
      profiles: [active],
      tasks: active.revisions[0].stages.flatMap(
        (stage) => stage.task_contracts,
      ),
      onRequest(path, options) {
        if (
          path === "/processing-profiles/profile-1/revisions" &&
          options?.method === "POST"
        ) {
          requests.push(options.json);
          if (requests.length === 1) throw new Error("Draft save failed");
          return {
            ...active.revisions[0],
            id: "saved-draft",
            lifecycle_state: "draft",
          };
        }
        return undefined;
      },
    });
    render(ProcessingSettings);
    await screen.findByText("Forensic capture");
    await fireEvent.click(
      screen.getByRole("button", { name: "Edit as successor" }),
    );
    await fireEvent.input(screen.getByLabelText("Stage 1 key"), {
      target: { value: "identify-carefully" },
    });
    await fireEvent.input(screen.getAllByLabelText("Timeout (seconds)")[0], {
      target: { value: "275" },
    });
    const save = screen.getByRole("button", { name: "Save successor draft" });
    const form = save.closest("form");
    if (!form) throw new Error("Successor form is missing");
    await fireEvent.submit(form);
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        expect.stringContaining("Draft save failed"),
        "danger",
      ),
    );
    expect(
      screen.getByRole("dialog", { name: "Edit processing successor" }),
    ).toBeTruthy();
    expect(screen.getByLabelText("Stage 1 key")).toHaveProperty(
      "value",
      "identify-carefully",
    );
    expect(screen.getAllByLabelText("Timeout (seconds)")[0]).toHaveProperty(
      "value",
      "275",
    );
    await fireEvent.submit(form);
    await waitFor(() => expect(requests).toHaveLength(2));
    expect(requests[1]).toEqual(requests[0]);
    expect(requests[0]).toMatchObject({
      resource_policy: active.revisions[0].resource_policy,
      stages: [
        {
          id: "generated-id-1",
          stable_key: "identify-carefully",
          timeout_seconds: 275,
          role_revision_id: "quick-revision-a",
          tool_policy_revision_id: "tool-policy-7",
          prompt_revision: "prompt-9",
          schema_revision: "schema-5",
          stage_policy: active.revisions[0].stages[0].stage_policy,
        },
        {
          id: "generated-id-2",
          prompt_revision: "prompt-10",
          schema_revision: "schema-6",
          stage_policy: active.revisions[0].stages[1].stage_policy,
        },
      ],
    });
    expect(active.revisions[0].stages[0].key).toBe("recognize");
    expect(active.revisions[0].stages[0].timeout_seconds).toBe(240);
    expect(newUuidMock).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(
      apiMock.mock.calls.some(([path]) =>
        /\/(test|activate|retire)$/.test(String(path)),
      ),
    ).toBe(false);
  });
});

describe("processing settings loading", () => {
  it("shows a failed load as an error with Retry and offers no setup until it loads", async () => {
    let down = true;
    setup({
      onRequest: (path) => {
        if (path === "/processing-profiles" && down)
          throw new Error("Server unavailable");
        return undefined;
      },
    });
    render(ProcessingSettings);

    await screen.findByText("Could not load the processing setup.");
    expect(screen.queryByText("No processing profile yet")).toBeNull();
    expect(screen.queryByText("No active generation model")).toBeNull();
    expect(
      screen.getByRole("button", { name: "Add processing" }),
    ).toHaveProperty("disabled", true);

    down = false;
    await fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText("No processing profile yet");
    expect(
      screen.getByRole("button", { name: "Add processing" }),
    ).toHaveProperty("disabled", false);
  });
});
