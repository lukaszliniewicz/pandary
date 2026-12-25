import { expect, test } from "@playwright/test";
const installationId = "018f159f-7ce2-7dc1-b15e-4c4f96a20613";
const origin = "https://pandary.example.test";
const activePhone = {
  id: "session-phone",
  account_id: "account-1",
  account_email: "owner@example.test",
  device_id: "device-phone",
  device_name: "Pixel 8",
  client_kind: "mobile",
  created_at: "2026-08-22T00:00:00Z",
  last_used_at: "2026-08-22T01:00:00Z",
  expires_at: "2026-09-22T00:00:00Z",
  refresh_expires_at: "2026-09-22T00:00:00Z",
  revoked_at: null,
  active: true,
  current: false,
};

const revokedApiToken = {
  ...activePhone,
  id: "session-api",
  device_id: "device-api",
  device_name: "Field test API",
  revoked_at: "2026-08-22T02:00:00Z",
  active: false,
};

const activeBrowserSession = {
  ...activePhone,
  id: "session-browser",
  device_id: "device-browser",
  device_name: "Linux x86_64 browser",
  client_kind: "web",
  refresh_expires_at: null,
};

const activeDevice = {
  id: "device-phone",
  account_id: "account-1",
  account_email: "owner@example.test",
  display_name: "Pixel 8",
  platform: "android",
  app_version: "0.2.0",
  api_version: "1",
  last_seen_at: "2026-08-22T01:00:00Z",
  revoked_at: null,
  created_at: "2026-08-22T00:00:00Z",
  current: false,
};

const revokedApiDevice = {
  ...activeDevice,
  id: "device-api",
  display_name: "Field test API",
  platform: "other",
  revoked_at: "2026-08-22T02:00:00Z",
};

const activeBrowserDevice = {
  ...activeDevice,
  id: "device-browser",
  display_name: "Linux x86_64 browser",
  platform: "web",
};

for (const width of [1280, 390]) {
  test(`account writes, password binding and QR cancellation at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    let signedIn = true;
    let phoneRevoked = false;
    let failedRevoke = false;
    let issues = 0;
    let passwords = 0;
    let lastGrantId = "";
    const writes: Array<{ path: string; body: unknown }> = [];
    await page.route("**/pandary-pairing.txt", (route) =>
      route.fulfill({ status: 404, body: "" }),
    );
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      if (request.method() !== "GET")
        writes.push({
          path,
          body: request.postData() ? request.postDataJSON() : null,
        });
      if (path === "/api/v1/auth/me" && !signedIn) {
        await route.fulfill({
          status: 401,
          contentType: "application/json",
          body: JSON.stringify({ detail: "Not authenticated" }),
        });
        return;
      }
      let body: unknown = [];
      if (path === "/api/v1/auth/me")
        body = {
          account_id: "019fc000-0000-7000-8000-000000000010",
          workspace_id: "019fc000-0000-7000-8000-000000000011",
          session_id: "019fc000-0000-7000-8000-000000000012",
          device_id: null,
          role: "owner",
          client_kind: "web",
          expires_at: "2027-10-01T00:00:00Z",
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

      if (path === "/api/v1/auth/status")
        body = {
          bootstrapped: true,
          bootstrap_token_required: false,
          bootstrap_available: false,
          bootstrap_state: "bootstrapped",
          expires_at: null,
          installation_id: installationId,
          canonical_origin: origin,
        };
      if (path === "/api/v1/health") body = { status: "ok" };
      if (path === "/api/v1/identity/sessions")
        body = {
          items: [
            {
              ...activePhone,
              revoked_at: phoneRevoked ? "2026-10-06T00:00:00Z" : null,
              active: !phoneRevoked,
            },
            activeBrowserSession,
            revokedApiToken,
          ],
          total: 3,
          next_cursor: null,
          has_more: false,
        };
      if (path === "/api/v1/identity/devices")
        body = {
          items: [activeDevice, activeBrowserDevice, revokedApiDevice],
          total: 3,
          next_cursor: null,
          has_more: false,
        };
      if (path === "/api/v1/auth/pairing-grants") {
        issues++;
        lastGrantId = `018f159f-7ce2-7dc1-b15e-${String(issues).padStart(12, "0")}`;
        body = {
          id: lastGrantId,
          grant: "fixture_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890",
          expires_at: new Date(Date.now() + 90_000).toISOString(),
          installation_id: installationId,
          canonical_origin: origin,
          account: { display_name: "Test owner", email: "owner@example.test" },
          workspace: { name: "Workshop" },
        };
      }
      if (path.endsWith("/revoke") && path.includes("/auth/pairing-grants/")) {
        if (!failedRevoke) {
          failedRevoke = true;
          await route.fulfill({
            status: 503,
            contentType: "application/json",
            body: JSON.stringify({ detail: "Temporary revoke failure" }),
          });
          return;
        }
        await route.fulfill({ status: 204 });
        return;
      }
      if (path === "/api/v1/auth/change-password") {
        passwords++;
        await route.fulfill({ status: 204 });
        return;
      }
      if (path === "/api/v1/identity/sessions/session-phone/revoke") {
        phoneRevoked = true;
        await route.fulfill({ status: 204 });
        return;
      }
      if (path === "/api/v1/auth/logout") {
        signedIn = false;
        await route.fulfill({ status: 204 });
        return;
      }
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    });
    await page.goto("/account");
    await expect(
      page.getByRole("heading", { name: "Your ways into Pandary." }),
    ).toBeVisible();
    await page
      .getByLabel("Current password", { exact: true })
      .fill("original password");
    await page
      .getByLabel("New password", { exact: true })
      .fill("replacement password");
    await page
      .getByLabel("Repeat new password", { exact: true })
      .fill("replacement password");
    await page
      .getByRole("button", { name: "Show New password", exact: true })
      .click();
    await expect(
      page.getByLabel("New password", { exact: true }),
    ).toHaveAttribute("type", "text");
    await page
      .getByRole("button", { name: "Change password", exact: true })
      .click();
    await expect(page.getByLabel("New password", { exact: true })).toHaveValue(
      "",
    );
    expect(passwords).toBe(1);
    expect(
      writes.find((x) => x.path === "/api/v1/auth/change-password")?.body,
    ).toEqual({
      current_password: "original password",
      new_password: "replacement password",
    });
    const issue = page.getByRole("button", {
      name: "Sign in this phone",
      exact: true,
    });
    await issue.click();
    const dialog = page.getByRole("dialog", {
      name: "Scan this QR on the phone",
    });
    await expect(
      dialog.getByRole("img", { name: "One-use phone sign-in QR code" }),
    ).toBeVisible();
    await expect(
      dialog.getByRole("button", { name: "Close phone sign-in QR" }),
    ).toBeFocused();
    await dialog.screenshot({
      path: testInfo.outputPath(`phone-signin-${width}.png`),
    });
    await page.keyboard.press("Escape");
    await expect(dialog.getByRole("alert")).toHaveText(
      "Temporary revoke failure",
    );
    await expect(
      dialog.getByRole("img", { name: "One-use phone sign-in QR code" }),
    ).toBeVisible();
    expect(issues).toBe(1);
    await dialog
      .getByRole("button", { name: "Cancel and revoke", exact: true })
      .click();
    await expect(dialog).toHaveCount(0);
    await expect(issue).toBeFocused();
    await issue.click();
    await expect(
      dialog.getByRole("img", { name: "One-use phone sign-in QR code" }),
    ).toBeVisible();
    await expect(
      dialog.getByRole("button", { name: "Cancel and revoke", exact: true }),
    ).toBeEnabled();
    const secondId = lastGrantId;
    await dialog
      .getByRole("button", { name: "Regenerate phone sign-in QR" })
      .click();
    await expect(
      dialog.getByRole("button", { name: "Cancel and revoke", exact: true }),
    ).toBeEnabled();
    expect(issues).toBe(3);
    const lastIssue = writes.findLastIndex(
      (x) => x.path === "/api/v1/auth/pairing-grants",
    );
    expect(writes[lastIssue - 1].path).toBe(
      `/api/v1/auth/pairing-grants/${secondId}/revoke`,
    );
    await dialog
      .getByRole("button", { name: "Cancel and revoke", exact: true })
      .click();
    await expect(dialog).toHaveCount(0);
    // Sessions and devices have their own tab and load only when it opens.
    await page
      .getByRole("button", { name: "Sessions & devices", exact: true })
      .click();
    await expect(
      page.getByText("Show expired and revoked sessions (1)"),
    ).toBeVisible();
    const session = page
      .locator(".ledger-row")
      .filter({ has: page.getByText("Pixel 8", { exact: true }) })
      .filter({
        has: page.getByRole("button", { name: "Revoke session", exact: true }),
      });
    await session
      .getByRole("button", { name: "Revoke session", exact: true })
      .click();
    await expect(
      page.getByText("Show expired and revoked sessions (2)"),
    ).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`account-${width}.png`),
      fullPage: true,
    });
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(width);
    await page.getByRole("button", { name: "Account", exact: true }).click();
    await page
      .getByRole("button", { name: "Sign out on this browser" })
      .click();
    await expect(page).toHaveURL(/\/login/);
    expect(errors).toEqual([]);
  });
}
