import { expect, test } from "@playwright/test";

const userCode = "BCDF-GHJK-LMNP";
const accountId = "018f159f-7ce2-7dc1-b15e-4c4f96a20610";
const workspaceId = "018f159f-7ce2-7dc1-b15e-4c4f96a20611";
const browserId = "018f159f-7ce2-7dc1-b15e-4c4f96a20612";

for (const width of [1280, 390]) {
  test(`app passwords and explicit browser approval at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 950 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    let credential: Record<string, unknown> | null = null;
    let status = "pending";
    let approvals = 0;
    await page.route("**/pandary-pairing.txt", (route) =>
      route.fulfill({ status: 404, body: "" }),
    );
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      let body: unknown = [];
      if (path === "/api/v1/auth/me")
        body = {
          account_id: accountId,
          workspace_id: workspaceId,
          session_id: browserId,
          device_id: null,
          role: "owner",
          client_kind: "web",
          expires_at: "2099-01-01T00:00:00Z",
          account: {
            id: accountId,
            email: "owner@example.test",
            display_name: "Test Owner",
            must_change_password: false,
          },
          workspace: { id: workspaceId, name: "Home", slug: "home" },
        };
      else if (path === "/api/v1/auth/status")
        body = {
          bootstrapped: true,
          installation_id: null,
          canonical_origin: null,
        };
      else if (path === "/api/v1/activity")
        body = { items: [], total: 0, next_cursor: null };
      else if (path === "/api/v1/integrations") {
        if (request.method() === "POST") {
          expect(request.headers()["x-pandary-workspace-id"]).toBe(workspaceId);
          const draft = request.postDataJSON();
          expect(draft.scopes).toEqual([
            "catalogue:read",
            "processing:run",
            "review:write",
          ]);
          credential = {
            id: draft.id,
            name: draft.name,
            scopes: draft.scopes,
            workspace_id: workspaceId,
            workspace_slug: "home",
            created_at: "2026-10-09T00:00:00Z",
            last_used_at: null,
            expires_at: "2099-01-01T00:00:00Z",
            revoked_at: null,
          };
          body = {
            credential,
            access_token: "pdy_it_synthetic_browser_fixture_not_a_real_secret",
          };
        } else body = credential ? [credential] : [];
      } else if (
        path.endsWith("/revoke") &&
        path.startsWith("/api/v1/integrations/")
      ) {
        expect(request.headers()["x-pandary-workspace-id"]).toBe(workspaceId);
        if (credential)
          credential = { ...credential, revoked_at: "2026-10-09T00:01:00Z" };
        await route.fulfill({ status: 204 });
        return;
      } else if (
        path ===
          `/api/v1/integration-authorizations/${userCode.replaceAll("-", "")}` ||
        path === `/api/v1/integration-authorizations/${userCode}`
      )
        body = {
          user_code: userCode,
          name: "Codex on Fedora",
          scopes: ["catalogue:read", "processing:run", "review:write"],
          expires_in_days: 365,
          workspace_slug: "home",
          expires_at: "2099-01-01T00:00:00Z",
          status,
        };
      else if (
        path.endsWith("/decide") &&
        path.startsWith("/api/v1/integration-authorizations/")
      ) {
        expect(request.headers()["x-pandary-workspace-id"]).toBe(workspaceId);
        expect(request.postDataJSON()).toEqual({ approve: true });
        approvals++;
        status = "approved";
        body = { status, credential: null };
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    });

    await page.goto("/account?tab=integrations");
    const integrations = page.getByRole("region", {
      name: "MCP & integrations",
    });
    await expect(integrations.getByLabel("MCP server URL")).toHaveValue(
      `${new URL(page.url()).origin}/api/v1/mcp`,
    );
    await expect(
      integrations.getByRole("button", { name: "Copy server URL" }),
    ).toBeVisible();
    await integrations.getByLabel("Client name").fill("Codex on Fedora");
    await integrations.getByLabel("Access").selectOption("processing");
    await integrations
      .getByRole("button", { name: "Create app password", exact: true })
      .click();
    await expect(
      integrations.getByLabel("App password", { exact: true }),
    ).toHaveAttribute("type", "password");
    await expect(
      integrations.getByText(/choose bearer-token authentication/),
    ).toBeVisible();
    await expect(integrations.locator("pre")).toBeHidden();
    await integrations.screenshot({
      path: testInfo.outputPath(`new-password-${width}.png`),
    });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
    await integrations.getByText("Local stdio setup", { exact: true }).click();
    await expect(integrations.locator("pre")).toContainText(
      "pandary-mcp-login",
    );
    await expect(
      integrations.getByLabel("App password", { exact: true }),
    ).toHaveAttribute("type", "password");
    await integrations
      .getByRole("button", { name: "Reveal", exact: true })
      .click();
    await expect(
      integrations.getByLabel("App password", { exact: true }),
    ).toHaveAttribute("type", "text");
    await integrations
      .getByRole("button", { name: "Dismiss the new app password" })
      .click();
    await expect(
      integrations.getByLabel("App password", { exact: true }),
    ).toHaveCount(0);
    await integrations
      .getByRole("button", { name: "Revoke Codex on Fedora" })
      .click();
    await expect(
      integrations.getByText("Expired or revoked · 1"),
    ).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`integrations-${width}.png`),
      fullPage: true,
    });

    await page.goto(`/account/integrations/approve?code=${userCode}`);
    await expect(
      page.getByRole("button", { name: "Approve access" }),
    ).toBeVisible();
    await expect(page.getByText(userCode, { exact: true })).toBeVisible();
    await expect(
      page.getByText("owner@example.test", { exact: true }),
    ).toBeVisible();
    expect(approvals).toBe(0);
    await page.screenshot({
      path: testInfo.outputPath(`approval-${width}.png`),
      fullPage: true,
    });
    await page.getByRole("button", { name: "Approve access" }).click();
    await expect(
      page.getByRole("heading", { name: "Codex on Fedora is connected" }),
    ).toBeVisible();
    expect(approvals).toBe(1);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
    expect(errors).toEqual([]);
  });
}
