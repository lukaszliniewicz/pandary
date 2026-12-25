import { expect, test } from "@playwright/test";
import type {
  TranscriptionSettingsView,
  TranscriptionJobView,
} from "../src/lib/transcription";

for (const width of [1280, 390]) {
  test(`Transcription version and remote retry recovery at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    let settings: TranscriptionSettingsView = {
      mode: "off",
      model_id: null,
      provider_connection_id: null,
      local_model_id: "parakeet-tdt-0.6b-v3-q8_0",
      version: 1,
    };
    let jobs: TranscriptionJobView[] = [
      {
        id: "job-one",
        state: "failed",
        provider_mode: "remote",
        model_id: "speech-v2",
        observation_id: "observation",
        media_asset_id: "media",
        attempts: 1,
        failure_code: "provider_outcome_unknown",
        created_at: "2026-10-06T10:00:00Z",
        completed_at: "2026-10-06T10:01:00Z",
      },
    ];
    const writes: Array<{ path: string; body: unknown }> = [];
    let putCount = 0;
    let retryCount = 0;
    let failJobsRead = false;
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
      if (path === "/api/v1/providers")
        body = [
          {
            id: "lan-provider",
            display_name: "LAN ASR",
            provider_type: "openai_compatible",
            lifecycle_state: "draft",
          },
        ];
      if (path === "/api/v1/transcription/settings") {
        body = settings;
        if (request.method() === "PUT") {
          const submitted = request.postDataJSON() as Record<string, unknown>;
          expect(submitted.expected_version).toBe(settings.version);
          writes.push({ path, body: submitted });
          putCount += 1;
          settings = {
            ...settings,
            mode: "remote",
            model_id: String(submitted.model_id),
            provider_connection_id: String(submitted.provider_connection_id),
            version: settings.version + 1,
          };
          if (putCount === 1) {
            await route.abort("failed");
            return;
          }
          body = settings;
        }
      }
      if (path === "/api/v1/transcription/jobs") {
        if (failJobsRead) {
          failJobsRead = false;
          await route.fulfill({
            status: 503,
            json: { detail: "Recent jobs unavailable" },
          });
          return;
        }
        body = { items: jobs };
      }
      if (path === "/api/v1/transcription/jobs/job-one/retry") {
        expect(request.method()).toBe("POST");
        writes.push({ path, body: request.postData() });
        retryCount += 1;
        if (retryCount === 1) {
          await route.abort("failed");
          return;
        }
        jobs = [
          {
            ...jobs[0],
            state: "queued",
            attempts: 0,
            failure_code: null,
            completed_at: null,
          },
        ];
        failJobsRead = true;
        body = jobs[0];
      }
      await route.fulfill({ json: body });
    });
    await page.goto("/settings?tab=Processing");
    const panel = page.locator(".transcription-settings");
    const mode = panel.getByLabel("Transcription method");
    const save = panel.getByRole("button", {
      name: "Save transcription settings",
    });
    await expect(save).toBeEnabled();
    await mode.selectOption("remote");
    await panel.getByLabel("Provider connection").selectOption("lan-provider");
    await panel.getByLabel("Transcription model ID").fill(" speech-v2 ");
    await save.click();
    await expect(
      panel.getByText(/Could not confirm the settings update/),
    ).toBeVisible();
    await expect(save).toBeDisabled();
    await expect(mode).toBeDisabled();
    await panel.getByRole("button", { name: "Refresh settings" }).click();
    await expect(
      panel.getByText(/Current saved settings: remote.*version 2/),
    ).toBeVisible();
    await expect(
      panel.getByText("This does not confirm the earlier request"),
    ).toBeVisible();
    await expect(save).toBeDisabled();
    expect(writes).toHaveLength(1);
    await panel.scrollIntoViewIfNeeded();
    await page.screenshot({
      path: testInfo.outputPath(`settings-review-${width}.png`),
      fullPage: true,
    });
    await panel
      .getByRole("button", { name: "Use draft for a new update" })
      .click();
    await save.click();
    await expect(save).toBeEnabled();
    expect(writes).toHaveLength(2);
    expect(writes[1].body).toMatchObject({
      expected_version: 2,
      model_id: "speech-v2",
    });
    await page.getByRole("button", { name: "Dismiss", exact: true }).click();
    const retry = panel.getByRole("button", { name: "Retry", exact: true });
    page.once("dialog", async (dialog) => {
      expect(dialog.message()).toMatch(/accepted and billed.*another charge/);
      await dialog.dismiss();
    });
    await retry.click();
    expect(retryCount).toBe(0);
    page.once("dialog", async (dialog) => {
      expect(dialog.message()).toContain("another charge");
      await dialog.accept();
    });
    await retry.click();
    await expect(panel.getByText(/Could not confirm the retry/)).toBeVisible();
    await expect(retry).toBeDisabled();
    await expect(save).toBeDisabled();
    await panel.getByRole("button", { name: "Refresh", exact: true }).click();
    await expect(
      panel.getByRole("button", { name: "Finish job review" }),
    ).toBeEnabled();
    await expect(
      panel.getByText("A missing or failed job does not confirm"),
    ).toBeVisible();
    await expect(retry).toBeDisabled();
    expect(retryCount).toBe(1);
    await panel.scrollIntoViewIfNeeded();
    await page.screenshot({
      path: testInfo.outputPath(`retry-review-${width}.png`),
      fullPage: true,
    });
    await panel.getByRole("button", { name: "Finish job review" }).click();
    page.once("dialog", (dialog) => dialog.accept());
    await retry.click();
    await expect(
      panel.getByText(
        "The retry was queued, but recent jobs could not be refreshed",
      ),
    ).toBeVisible();
    await expect(retry).toBeDisabled();
    expect(retryCount).toBe(2);
    await page.getByRole("button", { name: "Dismiss", exact: true }).click();
    await panel.scrollIntoViewIfNeeded();
    await page.screenshot({
      path: testInfo.outputPath(`committed-refresh-${width}.png`),
      fullPage: true,
    });
    await panel.getByRole("button", { name: "Refresh", exact: true }).click();
    await expect(
      panel.getByText("queued · remote · speech-v2", { exact: true }),
    ).toBeVisible();
    await expect(retry).toHaveCount(0);
    await expect(save).toBeEnabled();
    expect(writes).toHaveLength(4);
    expect(retryCount).toBe(2);
    expect(errors).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
    await panel.scrollIntoViewIfNeeded();
    await page.screenshot({
      path: testInfo.outputPath(`recovered-${width}.png`),
      fullPage: true,
    });
  });
}
