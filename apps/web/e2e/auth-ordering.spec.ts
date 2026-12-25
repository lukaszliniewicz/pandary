import { expect, test, type Route } from "@playwright/test";
import type { AuthResponse, Session } from "../src/lib/api/types";

function sessionFor(workspaceId: string, name: string): Session {
  return {
    account_id: "ordering-test-account",
    workspace_id: workspaceId,
    session_id: `ordering-session-${workspaceId}`,
    device_id: null,
    role: "member",
    client_kind: "web",
    expires_at: "2035-01-01T00:00:00Z",
    account: {
      id: "ordering-test-account",
      email: "ordering@example.test",
      display_name: "Ordering tester",
      must_change_password: false,
    },
    workspace: { id: workspaceId, name, slug: workspaceId },
  };
}

function authResponse(session: Session): AuthResponse {
  return {
    account: session.account,
    workspace: session.workspace,
    device_id: session.device_id,
    expires_at: session.expires_at,
    refresh_expires_at: null,
    role: session.role,
    csrf_token: null,
    access_token: null,
    refresh_token: null,
    token_type: null,
  };
}

async function json(route: Route, body: unknown, status = 200): Promise<void> {
  await route.fulfill({
    status,
    contentType: "application/json",
    body: JSON.stringify(body),
  });
}

test("late password refreshes cannot restore an old workspace or authenticated view after logout", async ({
  page,
}, testInfo) => {
  const garage = sessionFor("garage-a", "Garage A");
  const workshop = sessionFor("workshop-b", "Workshop B");
  let activeSession: Session | null = garage;
  let holdNextRead = false;
  const heldReads: Array<{ route: Route; snapshot: Session }> = [];
  let passwordChanges = 0;
  let logouts = 0;
  const unhandled: string[] = [];
  const pageErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  await page.route("**/pandary-pairing.txt", (route) =>
    route.fulfill({ status: 404, body: "" }),
  );
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path === "/api/v1/auth/me") {
      if (!activeSession)
        return json(route, { detail: "Not authenticated" }, 401);
      if (holdNextRead) {
        holdNextRead = false;
        heldReads.push({ route, snapshot: activeSession });
        return;
      }
      return json(route, activeSession);
    }
    if (path === "/api/v1/auth/status")
      return json(route, {
        bootstrapped: true,
        bootstrap_token_required: false,
        bootstrap_available: false,
        bootstrap_state: "bootstrapped",
        expires_at: null,
        installation_id: "019fc000-0000-7000-8000-000000000001",
        canonical_origin: "https://pandary.example.test",
      });
    if (path === "/api/v1/auth/verification")
      return json(route, {
        provider: null,
        required: false,
        turnstile_site_key: null,
        turnstile_action: null,
      });
    if (path === "/api/v1/health") return json(route, { status: "ok" });
    if (path === "/api/v1/review" && request.method() === "GET")
      return json(route, { proposals: [], affected_record_count: 0 });
    if (path === "/api/v1/identity/workspaces")
      return json(
        route,
        [garage, workshop].map((value) => ({
          ...value.workspace,
          role: value.role,
          membership_id: `membership-${value.workspace_id}`,
          membership_version: 1,
          current: activeSession?.workspace_id === value.workspace_id,
        })),
      );
    if (
      path === "/api/v1/auth/change-password" &&
      request.method() === "POST"
    ) {
      expect(request.postDataJSON()).toEqual({
        current_password: "current-test-password",
        new_password: "changed-test-password",
      });
      passwordChanges += 1;
      holdNextRead = true;
      return route.fulfill({ status: 204 });
    }
    if (
      path === "/api/v1/auth/switch-workspace" &&
      request.method() === "POST"
    ) {
      expect(request.postDataJSON()).toEqual({
        workspace_id: workshop.workspace_id,
      });
      activeSession = workshop;
      return json(route, authResponse(workshop));
    }
    if (path === "/api/v1/auth/logout" && request.method() === "POST") {
      logouts += 1;
      activeSession = null;
      return route.fulfill({ status: 204 });
    }
    if (path === "/api/v1/auth/second-factor")
      return json(route, {
        enabled: false,
        confirmed_at: null,
        recovery_codes_left: 0,
      });
    unhandled.push(`${request.method()} ${path}`);
    return json(route, { detail: `Unmocked ${path}` }, 501);
  });

  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/account");
  await expect(page.locator(".workspace-copy strong")).toHaveText("Garage A");
  await expect(
    page.getByRole("heading", { name: "Change password" }),
  ).toBeVisible();

  // The late read is discarded, so nothing on the page changes to wait for.
  // Wait for the browser to receive it, then for a task to run after the
  // microtasks that would apply it.
  async function releaseHeldRead(index: number): Promise<void> {
    const finished = page.waitForEvent(
      "requestfinished",
      (request) => request === heldReads[index].route.request(),
    );
    await json(heldReads[index].route, heldReads[index].snapshot);
    await finished;
    await page.evaluate(
      () => new Promise<void>((resolve) => setTimeout(resolve, 100)),
    );
  }

  async function startPasswordRefresh(): Promise<void> {
    await page
      .getByLabel("Current password", { exact: true })
      .fill("current-test-password");
    await page
      .getByLabel("New password", { exact: true })
      .fill("changed-test-password");
    await page
      .getByLabel("Repeat new password", { exact: true })
      .fill("changed-test-password");
    await page
      .getByRole("button", { name: "Change password", exact: true })
      .click();
  }

  await startPasswordRefresh();
  await expect.poll(() => heldReads.length).toBe(1);
  await page.getByLabel("Choose workspace").click();
  await page.getByRole("button", { name: /Workshop B/ }).click();
  await expect(page.locator(".workspace-copy strong")).toHaveText("Workshop B");
  await expect(
    page.getByRole("heading", { name: "Change password" }),
  ).toBeVisible();

  // Observe transient remounts as well as the final state; a later 401 could hide a regression.
  await page.evaluate(() => {
    document.documentElement.dataset.oldWorkspaceSeen = "false";
    new MutationObserver(() => {
      if (
        document.querySelector(".workspace-copy strong")?.textContent ===
        "Garage A"
      ) {
        document.documentElement.dataset.oldWorkspaceSeen = "true";
      }
    }).observe(document.body, {
      childList: true,
      subtree: true,
      characterData: true,
    });
  });
  await releaseHeldRead(0);
  await expect(page.locator(".workspace-copy strong")).toHaveText("Workshop B");
  expect(
    await page.locator("html").getAttribute("data-old-workspace-seen"),
  ).toBe("false");
  await page.screenshot({
    path: testInfo.outputPath("auth-workspace-retained.png"),
  });

  await startPasswordRefresh();
  await expect.poll(() => heldReads.length).toBe(2);
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Sign in to Pandary" }),
  ).toBeVisible();
  await expect(page.locator(".app-frame")).toHaveCount(0);
  expect(logouts).toBe(1);

  await page.evaluate(() => {
    document.documentElement.dataset.authenticatedViewReappeared = "false";
    new MutationObserver(() => {
      if (document.querySelector(".app-frame")) {
        document.documentElement.dataset.authenticatedViewReappeared = "true";
      }
    }).observe(document.body, { childList: true, subtree: true });
  });
  await releaseHeldRead(1);
  await expect(
    page.getByRole("heading", { name: "Sign in to Pandary" }),
  ).toBeVisible();
  await expect(page.locator(".app-frame")).toHaveCount(0);
  expect(
    await page
      .locator("html")
      .getAttribute("data-authenticated-view-reappeared"),
  ).toBe("false");
  expect(passwordChanges).toBe(2);
  expect(logouts).toBe(1);
  expect(unhandled).toEqual([]);
  expect(pageErrors).toEqual([]);
  await page.screenshot({
    path: testInfo.outputPath("auth-logout-retained.png"),
  });
});
