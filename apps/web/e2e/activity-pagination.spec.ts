import { expect, test } from "@playwright/test";
import type { ActivityEvent, Job } from "../src/lib/api/types";

const a = "00000000-0000-4000-8000-000000000001",
  b = "00000000-0000-4000-8000-000000000002";
const cursor = "00000000-0000-4000-8000-000000000023";
const olderCursor = "00000000-0000-4000-8000-000000000021";
const event = (id: string, action: string): ActivityEvent => ({
  id,
  action,
  subject_type: "node",
  subject_id: null,
  detail: {},
  occurred_at: "2026-10-06T12:00:00Z",
});
const job: Job = {
  id: "00000000-0000-4000-8000-000000000123",
  record_type: "processing_run",
  kind: "processing.object",
  state: "failed_permanent",
  priority: 100,
  subject_type: "node",
  subject_id: "00000000-0000-4000-8000-000000000124",
  created_at: "2026-10-06T12:00:00Z",
  available_at: null,
  failure_code: "provider_failed",
  failure_detail: "Provider failed",
  stage_count: 1,
  latency_ms: null,
  estimated_cost: null,
  cost_currency: null,
  delivery_attempts: null,
  retry_generation: null,
  current_delivery_attempt_id: null,
  retryable: true,
  retry_guidance: null,
};
function gate() {
  let release!: () => void;
  const promise = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { promise, release };
}
for (const width of [1280, 390]) {
  test(`Activity audit pagination owns rows and continuation at ${width}px`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    let workspace = a,
      initialReads = 0,
      olderReads = 0,
      writes = 0;
    const page2 = gate(),
      staleRefresh = gate(),
      staleScope = gate();
    const requests: Array<{
      cursor: string | null;
      workspace: string | undefined;
    }> = [];
    const session = () => ({
      account_id: "account",
      workspace_id: workspace,
      session_id: `session-${workspace}`,
      device_id: `device-${workspace}`,
      role: "member",
      client_kind: "web",
      expires_at: "2027-01-01T00:00:00Z",
      account: {
        id: "account",
        email: "test@example.test",
        display_name: "Test",
        must_change_password: false,
      },
      workspace: {
        id: workspace,
        name: workspace === a ? "Workshop" : "Garage",
        slug: workspace === a ? "workshop" : "garage",
      },
    });
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request(),
        url = new URL(request.url()),
        path = url.pathname;
      let body: unknown = [];
      if (path === "/api/v1/auth/me") body = session();
      if (path === "/api/v1/identity/workspaces")
        body = [a, b].map((id) => ({
          id,
          name: id === a ? "Workshop" : "Garage",
          slug: id === a ? "workshop" : "garage",
          role: "member",
          membership_id: `membership-${id}`,
          membership_version: 1,
          current: id === workspace,
        }));
      if (path === "/api/v1/auth/switch-workspace") {
        workspace = request.postDataJSON().workspace_id;
        body = { ...session(), csrf_token: null };
      }
      if (path === "/api/v1/jobs") body = { jobs: [job] };
      if (path === "/api/v1/diagnostics/logs") {
        await route.fulfill({
          status: 403,
          json: { detail: "Administrator required" },
        });
        return;
      }
      if (path === "/api/v1/activity") {
        const next = url.searchParams.get("cursor");
        if (!next) {
          initialReads++;
          body = {
            events:
              workspace === b
                ? [event(b, "garage.current")]
                : initialReads === 1
                  ? [event(cursor, "capture.first")]
                  : [event(cursor, "capture.refreshed")],
            next_cursor: workspace === b ? null : cursor,
            next_before: "2026-10-06T12:00:00Z",
          };
        } else {
          const requestNumber = ++olderReads;
          requests.push({
            cursor: next,
            workspace: request.headers()["x-pandary-workspace-id"],
          });
          expect(request.headers()["x-pandary-workspace-id"]).toBe(a);
          if (requestNumber === 1) {
            await route.fulfill({
              status: 503,
              json: { detail: "Older page temporarily unavailable" },
            });
            return;
          }
          if (requestNumber === 2) {
            await page2.promise;
            body = {
              events: [
                event(cursor, "capture.first"),
                event(olderCursor, "capture.older"),
                event(olderCursor, "capture.older"),
              ],
              next_cursor: olderCursor,
              next_before: null,
            };
          }
          if (requestNumber === 3) {
            await staleRefresh.promise;
            body = {
              events: [event("stale-refresh", "private.old.refresh")],
              next_cursor: null,
              next_before: null,
            };
          }
          if (requestNumber === 4) {
            await staleScope.promise;
            body = {
              events: [event("stale-scope", "private.old.workspace")],
              next_cursor: null,
              next_before: null,
            };
          }
        }
      }
      if (path.includes("/retry") || path.includes("/cancel")) writes++;
      if (path === "/api/v1/health") body = { status: "ok" };
      if (path === "/api/v1/review")
        body = { affected_record_count: 0, proposals: [] };
      if (path === "/api/v1/meta")
        body = {
          name: "Pandary",
          descriptor: "A directory for physical things",
          api_version: "v1",
          python_target: "3.14",
        };
      if (path === "/api/v1/ready")
        body = { status: "ready", checks: { database: "ok", migration: "ok" } };
      await route.fulfill({ json: body });
    });
    const shot = async (name: string) => {
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      await page.screenshot({
        path: info.outputPath(`${name}-${width}.png`),
        fullPage: true,
      });
    };
    await page.goto("/activity");
    await page
      .getByRole("button", { name: "Audit trail", exact: true })
      .click();
    const older = () =>
      page.getByRole("button", { name: "Load older activity", exact: true });
    await expect(
      page.getByText("capture · first", { exact: true }),
    ).toBeVisible();
    await older().click();
    await expect(page.getByRole("alert")).toContainText(
      "Older page temporarily unavailable",
    );
    await expect(
      page.getByText("capture · first", { exact: true }),
    ).toBeVisible();
    await shot("page-failure-retained");
    await older().click();
    await expect.poll(() => olderReads).toBe(2);
    const loading = page.getByRole("button", {
      name: "Loading older activity…",
      exact: true,
    });
    await expect(loading).toBeDisabled();
    await loading.evaluate((element) => (element as HTMLButtonElement).click());
    expect(olderReads).toBe(2);
    await shot("page-read-locked");
    page2.release();
    await expect(
      page.getByText("capture · older", { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByText("capture · first", { exact: true }),
    ).toHaveCount(1);
    await expect(
      page.getByText("capture · older", { exact: true }),
    ).toHaveCount(1);
    expect(requests[0]).toEqual(requests[1]);
    await expect(page.getByRole("alert")).toHaveCount(0);
    await shot("tied-rows-appended");
    await older().click();
    await expect.poll(() => olderReads).toBe(3);
    await page.getByRole("button", { name: "Refresh", exact: true }).click();
    await expect(
      page.getByText("capture · refreshed", { exact: true }),
    ).toBeVisible();
    const refreshedResponse = page.waitForResponse(
      (response) =>
        new URL(response.url()).searchParams.get("cursor") === olderCursor,
    );
    staleRefresh.release();
    await (await refreshedResponse).finished();
    await page.evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    );
    await expect(
      page.getByText("private · old · refresh", { exact: true }),
    ).toHaveCount(0);
    await expect(older()).toBeEnabled();
    await shot("refresh-replaced");
    await older().click();
    await expect.poll(() => olderReads).toBe(4);
    if (width === 390)
      await page.getByRole("button", { name: "Open navigation" }).click();
    await page.getByLabel("Choose workspace").click();
    await page.getByRole("button", { name: /Garage garage/ }).click();
    await expect(page.getByLabel("Choose workspace")).toContainText("Garage");
    await page.getByRole("button", { name: "Dismiss", exact: true }).click();
    await page
      .getByRole("button", { name: "Audit trail", exact: true })
      .click();
    await expect(
      page.getByText("garage · current", { exact: true }),
    ).toBeVisible();
    const scopedResponse = page.waitForResponse(
      (response) =>
        new URL(response.url()).searchParams.get("cursor") === cursor,
    );
    staleScope.release();
    await (await scopedResponse).finished();
    await page.evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    );
    await expect(
      page.getByText("private · old · workspace", { exact: true }),
    ).toHaveCount(0);
    await expect(
      page.getByText("capture · refreshed", { exact: true }),
    ).toHaveCount(0);
    await expect(older()).toHaveCount(0);
    await shot("workspace-replaced");
    await page
      .getByRole("button", { name: "Queue ledger", exact: true })
      .click();
    await expect(
      page.getByRole("button", { name: "Retry", exact: true }),
    ).toBeEnabled();
    expect(writes).toBe(0);
    expect(errors).toEqual([]);
    await expect(page.locator(".toast.danger")).toHaveCount(0);
  });
}
