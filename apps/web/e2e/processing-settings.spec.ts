import { expect, test } from "@playwright/test";
import type { ProcessingProfile, TaskContract } from "../src/lib/api/types";

const task: TaskContract = {
  id: "visual-task",
  key: "visual",
  revision: 1,
  display_name: "Visual identification",
  input_schema: {},
  output_schema: {},
  capability_requirements: {},
  validation_policy: {},
  resource_policy: {},
  privacy_class: "private",
  partial_output_useful: true,
};
const active: ProcessingProfile = {
  id: "profile-1",
  key: "forensic",
  display_name: "Forensic capture",
  description: "Preserve the pinned workflow",
  is_capture_default: false,
  revisions: [
    {
      id: "revision-active",
      revision: 4,
      execution_mode: "provider",
      execution_policy: "decomposed",
      decomposition_policy: "suggest",
      lifecycle_state: "active",
      resource_policy: { queue_priority: 7, lanes: { visual: "reserved" } },
      stages: [
        {
          id: "stage-1",
          key: "recognize",
          position: 0,
          role_revision_id: "role-retired",
          task_contracts: [task],
          tool_policy_revision_id: "policy-retired",
          reasoning_preset: "deep",
          prompt_revision: "prompt-9",
          schema_revision: "schema-5",
          timeout_seconds: 240,
          maximum_attempts: 4,
          stage_policy: { require_reasoning_control: true, output_limit: 3 },
        },
      ],
      activated_at: "2026-08-11T00:00:00Z",
      retired_at: null,
      created_at: "2026-08-10T00:00:00Z",
    },
  ],
};
const tested = {
  ...active.revisions[0],
  id: "revision-tested",
  revision: 5,
  lifecycle_state: "tested",
  activated_at: null,
};

for (const width of [1280, 390]) {
  test(`processing successor preserves a dirty draft and activation remains explicit at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    let profiles = [{ ...active, revisions: [tested, ...active.revisions] }];
    const saves: Array<Record<string, unknown>> = [];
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
      if (path === "/api/v1/transcription/settings")
        body = {
          mode: "off",
          model_id: null,
          provider_connection_id: null,
          local_model_id: "parakeet-tdt-0.6b-v3-q8_0",
          version: 1,
        };
      if (path === "/api/v1/transcription/jobs") body = { items: [] };
      if (path === "/api/v1/task-contracts") body = [task];
      if (path === "/api/v1/processing-profiles") body = profiles;
      if (path === "/api/v1/tool-policies")
        body = [
          {
            id: "policy-retired",
            display_name: "Pinned tools",
            revision: 7,
            lifecycle_state: "retired",
          },
        ];
      if (
        path === "/api/v1/processing-profiles/profile-1/revisions" &&
        request.method() === "POST"
      ) {
        saves.push(request.postDataJSON() as Record<string, unknown>);
        if (saves.length === 1) {
          status = 503;
          body = { detail: "Draft save failed" };
        } else
          body = {
            ...active.revisions[0],
            id: "saved-draft",
            revision: 6,
            lifecycle_state: "draft",
          };
      }
      if (
        path ===
          "/api/v1/processing-profiles/profile-1/revisions/revision-tested/activate" &&
        request.method() === "POST"
      ) {
        profiles = [
          {
            ...active,
            revisions: [
              { ...tested, lifecycle_state: "active" },
              { ...active.revisions[0], lifecycle_state: "retired" },
            ],
          },
        ];
        body = { lifecycle_state: "active" };
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    });
    await page.goto("/settings?tab=Processing");
    await page
      .getByRole("button", { name: "Edit as successor", exact: true })
      .click();
    const editor = page.getByRole("dialog", {
      name: "Edit processing successor",
    });
    await expect(editor.getByLabel("Stable key")).toBeDisabled();
    await expect(editor.getByLabel("Active role assignment")).toHaveValue(
      "role-retired",
    );
    await expect(
      editor.getByRole("combobox", { name: "Tool policy", exact: true }),
    ).toHaveValue("policy-retired");
    await editor.getByLabel("Stage 1 key").fill("identify-carefully");
    await editor.getByLabel("Timeout (seconds)").fill("275");
    await editor.getByRole("button", { name: "Save successor draft" }).click();
    await expect(
      page.getByText(/Could not save successor draft.*Draft save failed/),
    ).toBeVisible();
    await expect(editor.getByLabel("Stage 1 key")).toHaveValue(
      "identify-carefully",
    );
    await expect(editor.getByLabel("Timeout (seconds)")).toHaveValue("275");
    await page.screenshot({
      path: testInfo.outputPath(`processing-dirty-${width}.png`),
      fullPage: true,
      animations: "disabled",
    });
    await editor.getByRole("button", { name: "Save successor draft" }).click();
    await expect(editor).toBeHidden();
    expect(saves).toHaveLength(2);
    expect(saves[1]).toEqual(saves[0]);
    expect(saves[0]).toMatchObject({
      resource_policy: active.revisions[0].resource_policy,
      stages: [
        {
          stable_key: "identify-carefully",
          timeout_seconds: 275,
          role_revision_id: "role-retired",
          tool_policy_revision_id: "policy-retired",
          prompt_revision: "prompt-9",
          schema_revision: "schema-5",
          stage_policy: active.revisions[0].stages[0].stage_policy,
        },
      ],
    });
    await page
      .getByRole("button", { name: "Advanced processing", exact: true })
      .click();
    await page
      .getByRole("button", { name: /Forensic capture.*revisions/ })
      .click();
    await page.getByRole("button", { name: "Activate", exact: true }).click();
    const preview = page.getByRole("dialog", {
      name: "Activate processing revision",
    });
    await expect(
      preview.getByText("Forensic capture v5 · tested"),
    ).toBeVisible();
    await expect(
      preview.getByText("Forensic capture v4", { exact: true }),
    ).toBeVisible();
    expect(writes).toEqual([
      "/api/v1/processing-profiles/profile-1/revisions",
      "/api/v1/processing-profiles/profile-1/revisions",
    ]);
    await page.screenshot({
      path: testInfo.outputPath(`processing-activation-${width}.png`),
      fullPage: true,
      animations: "disabled",
    });
    await preview.getByRole("button", { name: "Confirm activation" }).click();
    await expect(preview).toBeHidden();
    await expect(page.getByText("active v5").first()).toBeVisible();
    expect(writes).toEqual([
      "/api/v1/processing-profiles/profile-1/revisions",
      "/api/v1/processing-profiles/profile-1/revisions",
      "/api/v1/processing-profiles/profile-1/revisions/revision-tested/activate",
    ]);
    expect(errors).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
  });
}
