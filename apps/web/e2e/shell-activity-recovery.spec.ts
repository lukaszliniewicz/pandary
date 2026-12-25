import { expect, test } from "@playwright/test";
import type { Job } from "../src/lib/api/types";

const runId = "019fc000-0000-7000-8000-000000000021";
const eventId = "019fc000-0000-7000-8000-000000000022";
const run: Job = {
  id: runId,
  record_type: "processing_run",
  kind: "processing.object",
  state: "failed_permanent",
  priority: 100,
  subject_type: "node",
  subject_id: "toolbox-node",
  created_at: "2026-10-06T12:00:00Z",
  available_at: null,
  failure_code: "provider_failed",
  failure_detail: "Provider request failed",
  stage_count: 1,
  latency_ms: 1250,
  estimated_cost: "0.001",
  cost_currency: "USD",
  delivery_attempts: null,
  retry_generation: null,
  current_delivery_attempt_id: null,
  retryable: true,
  retry_guidance: "Review before another provider attempt",
};
const event: Job = {
  ...run,
  id: eventId,
  record_type: "outbox_event",
  kind: "media.upload",
  state: "dead_letter",
  retry_generation: 0,
  delivery_attempts: 2,
  stage_count: null,
};
for (const width of [1280, 390])
  for (const role of ["member", "owner"]) {
    test(`Activity exact recovery and shell lifetime for ${role} at ${width}px`, async ({
      page,
    }, testInfo) => {
      await page.clock.install({ time: new Date("2026-10-06T12:00:00Z") });
      await page.setViewportSize({ width, height: 900 });
      const errors: string[] = [];
      page.on("pageerror", (error) => errors.push(error.message));
      let workspace = "workshop",
        healthReads = 0,
        writes = 0,
        failRead = false;
      let rows = [run, event];
      const retries: Array<{ path: string; key: string }> = [];
      let releaseHealth!: () => void;
      const healthGate = new Promise<void>((resolve) => {
        releaseHealth = resolve;
      });
      const session = () => ({
        account_id: "account",
        workspace_id: workspace,
        session_id: `session-${workspace}`,
        device_id: `device-${workspace}`,
        role,
        client_kind: "web",
        expires_at: "2027-10-01T00:00:00Z",
        account: {
          id: "account",
          email: "owner@example.test",
          display_name: "Test user",
          must_change_password: false,
        },
        workspace: {
          id: workspace,
          name: workspace === "workshop" ? "Workshop" : "Garage",
          slug: workspace,
        },
      });
      await page.route("**/api/v1/**", async (route) => {
        const request = route.request(),
          url = new URL(request.url()),
          path = url.pathname;
        let body: unknown = [];
        if (path === "/api/v1/auth/me") body = session();
        if (path === "/api/v1/identity/workspaces")
          body = ["workshop", "garage"].map((id) => ({
            id,
            name: id === "workshop" ? "Workshop" : "Garage",
            slug: id,
            role,
            membership_id: `membership-${id}`,
            membership_version: 1,
            current: id === workspace,
          }));
        if (path === "/api/v1/auth/switch-workspace") {
          workspace = request.postDataJSON().workspace_id;
          rows = [];
          body = {
            ...session(),
            device_id: "ignored-post-device",
            csrf_token: null,
          };
        }
        if (path === "/api/v1/health") {
          if (++healthReads === 1) await healthGate;
          body = { status: "ok" };
        }
        if (path === "/api/v1/review")
          body = {
            affected_record_count: workspace === "workshop" ? 2 : 0,
            proposals: [],
          };
        if (path === "/api/v1/meta")
          body = {
            name: "Pandary",
            descriptor: "A directory for physical things",
            api_version: "v1",
            python_target: "3.14",
          };
        if (path === "/api/v1/ready")
          body = {
            status: "ready",
            checks: { database: "ok", migration: "ok" },
          };
        if (path === "/api/v1/jobs") {
          if (failRead) {
            failRead = false;
            await route.fulfill({
              status: 503,
              json: { detail: "Job ledger unavailable" },
            });
            return;
          }
          body = { jobs: rows };
        }
        if (path === "/api/v1/activity") body = { events: [] };
        if (path === "/api/v1/diagnostics/logs") {
          if (role === "member") {
            await route.fulfill({
              status: 403,
              json: { detail: "Administrator required" },
            });
            return;
          }
          body = {
            entries: [
              {
                sequence: 1,
                occurred_at: "2026-10-06T12:00:00Z",
                level: "info",
                component: "api",
                summary: "Workspace diagnostics ready",
                detail: { request_id: "safe-request" },
              },
            ],
            scope: "current_api_process",
            retention: "bounded_memory",
            next_before_sequence: null,
          };
        }
        if (path === `/api/v1/processing-runs/${runId}/retry`) {
          expect(request.method()).toBe("POST");
          retries.push({ path, key: request.headers()["idempotency-key"] });
          expect(retries.at(-1)?.key).toMatch(/^[\da-f-]{36}$/);
          writes++;
          if (writes === 1) {
            rows = [];
            await route.abort("failed");
            return;
          }
          if (writes === 2) {
            expect(retries[1]).toEqual(retries[0]);
            rows = [run, event];
          } else {
            expect(retries[2].key).not.toBe(retries[0].key);
            rows = [
              {
                ...run,
                state: "runnable",
                retryable: false,
                failure_detail: null,
                retry_guidance: null,
              },
              event,
            ];
            failRead = true;
          }
          body = {
            id: runId,
            state: "runnable",
            input_manifest: { retry_generation: writes === 2 ? 1 : 2 },
            retry_idempotency_supported: true,
          };
        }
        if (path === `/api/v1/jobs/${eventId}/retry`) {
          expect(request.method()).toBe("POST");
          expect(request.headers()["idempotency-key"]).toMatch(
            /^[\da-f-]{36}$/,
          );
          rows = rows.map((row) =>
            row.id === eventId
              ? {
                  ...row,
                  state: "pending",
                  retryable: false,
                  retry_generation: 1,
                  failure_detail: null,
                  retry_guidance: null,
                }
              : row,
          );
          body = { ...rows.find((row) => row.id === eventId) };
        }
        if (path === `/api/v1/processing-runs/${runId}/cancel`) {
          expect(request.postDataJSON()).toEqual({
            reason: "Cancelled from the activity ledger",
          });
          rows = rows.map((row) =>
            row.id === runId
              ? { ...row, state: "cancelled", retryable: false }
              : row,
          );
          body = {
            run_id: runId,
            state: "cancelled",
            requested_at: "2026-10-06T12:00:00Z",
          };
        }
        if (path === `/api/v1/jobs/${eventId}/attempts`)
          body = { attempts: [] };
        await route.fulfill({ json: body });
      });
      const capture = async (label: string) => {
        expect(
          await page.evaluate(
            () => document.documentElement.scrollWidth <= window.innerWidth,
          ),
        ).toBe(true);
        await page.screenshot({
          path: testInfo.outputPath(`${label}-${role}-${width}.png`),
          fullPage: true,
        });
      };
      await page.goto("/activity");
      const runRow = page
        .locator(".job-entry")
        .filter({ hasText: "processing · object" });
      await expect(
        runRow.getByRole("button", { name: "Retry", exact: true }),
      ).toBeEnabled();
      // Longer than the 15 s poll, shorter than the 30 s request timeout: a
      // health check still in flight must not be joined by another.
      await page.clock.runFor(25_000);
      expect(healthReads).toBe(1);
      releaseHealth();
      await expect(page.locator(".connection-label")).toHaveText("Online");
      await runRow.getByRole("button", { name: "Retry", exact: true }).click();
      await expect(
        page.getByRole("button", { name: "Retry same request", exact: true }),
      ).toBeEnabled();
      await page.getByRole("button", { name: "Refresh", exact: true }).click();
      await expect(
        page.getByRole("heading", { name: "No activity yet" }),
      ).toBeVisible();
      await expect(
        page.getByRole("button", { name: "Finish action review" }),
      ).toBeDisabled();
      expect(writes).toBe(1);
      await capture("uncertain");
      await page.getByRole("button", { name: "Retry same request" }).click();
      await expect(
        page.getByText(/The earlier request is confirmed/),
      ).toBeVisible();
      await expect(
        runRow.getByRole("button", { name: "Retry", exact: true }),
      ).toBeDisabled();
      await page.getByRole("button", { name: "Dismiss", exact: true }).click();
      await capture("replay-review");
      await page.getByRole("button", { name: "Finish action review" }).click();
      await runRow.getByRole("button", { name: "Retry", exact: true }).click();
      await expect(
        page.getByText("Job ledger unavailable", { exact: true }),
      ).toBeVisible();
      await expect(
        page.getByRole("button", { name: "Retry same request" }),
      ).toHaveCount(0);
      expect(writes).toBe(3);
      await page.getByRole("button", { name: "Dismiss", exact: true }).click();
      await capture("confirmed-read-failure");
      await page.getByRole("button", { name: "Refresh", exact: true }).click();
      await expect(runRow.getByText("runnable", { exact: true })).toBeVisible();
      expect(writes).toBe(3);
      const outbox = page
        .locator(".job-entry")
        .filter({ hasText: "media · upload" });
      await outbox
        .getByRole("button", { name: "Attempts", exact: true })
        .click();
      await expect(
        outbox.getByText("No delivery attempts were recorded."),
      ).toBeVisible();
      await outbox.getByRole("button", { name: "Retry", exact: true }).click();
      await expect(
        outbox.getByRole("button", { name: "Retry", exact: true }),
      ).toHaveCount(0);
      await page.getByRole("button", { name: "Dismiss", exact: true }).click();
      await runRow.getByRole("button", { name: "Cancel", exact: true }).click();
      await expect(
        runRow.getByText("cancelled", { exact: true }),
      ).toBeVisible();
      await page.getByRole("button", { name: "Dismiss", exact: true }).click();
      await page.getByRole("button", { name: "Logs", exact: true }).click();
      await expect(
        page.getByText(
          role === "member"
            ? /requires an administrator/
            : /cleared on restart/,
        ),
      ).toBeVisible();
      await capture("logs");
      // Switch through the real auth/store path; old workspace feeds and recovery are cleared.
      if (width === 390)
        await page.getByRole("button", { name: "Open navigation" }).click();
      await page.getByLabel("Choose workspace").click();
      await page.getByRole("button", { name: /Garage garage/ }).click();
      await expect(page.getByLabel("Choose workspace")).toContainText("Garage");
      if (width === 390)
        await expect(page.locator(".sidebar")).not.toHaveClass(/\bopen\b/);
      await page.getByRole("button", { name: "Dismiss", exact: true }).click();
      await page
        .getByRole("button", { name: "Queue ledger", exact: true })
        .click();
      await expect(
        page.getByRole("heading", { name: "No activity yet" }),
      ).toBeVisible();
      await expect(page.getByLabel("Activity recovery")).toHaveCount(0);
      expect(errors).toEqual([]);
      await expect(page.locator(".toast.danger")).toHaveCount(0);
    });
  }
