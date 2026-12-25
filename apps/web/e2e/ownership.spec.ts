import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const account = {
  id: "019fc000-0000-7000-8000-000000000010",
  email: "owner@example.test",
  display_name: "Olga",
  must_change_password: false,
};
const member = (id: string, name: string, role: string) => ({
  id,
  account_id: id,
  email: `${name.toLowerCase()}@example.test`,
  display_name: name,
  role,
  version: 2,
  active: true,
  must_change_password: false,
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
});

async function noViolations(page: Page): Promise<void> {
  const report = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21aa"])
    .analyze();
  expect(report.violations).toEqual([]);
}

for (const width of [1280, 390]) {
  test(`hands a workspace over, then deletes the account at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 860 });
    let role = "owner";
    let signedIn = true;
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname.replace("/api/v1", "");
      let status = 200;
      let body: unknown = [];
      if (path === "/auth/me") {
        status = signedIn ? 200 : 401;
        body = signedIn
          ? {
              account_id: account.id,
              workspace_id: "019fc000-0000-7000-8000-000000000011",
              session_id: "019fc000-0000-7000-8000-000000000012",
              device_id: null,
              role,
              client_kind: "web",
              expires_at: "2027-10-01T00:00:00Z",
              account,
              workspace: {
                id: "019fc000-0000-7000-8000-000000000011",
                name: "Home",
                slug: "home",
              },
            }
          : { detail: "Not authenticated" };
      }
      if (path === "/auth/status")
        body = {
          bootstrapped: true,
          bootstrap_token_required: false,
          bootstrap_available: false,
          bootstrap_state: "bootstrapped",
          expires_at: null,
          installation_id: "018f159f-7ce2-7dc1-b15e-4c4f96a20613",
          canonical_origin: "https://pandary.example.test",
        };
      if (path === "/auth/verification")
        body = {
          provider: null,
          required: false,
          turnstile_site_key: null,
          turnstile_action: null,
        };
      if (path === "/health") body = { status: "ok" };
      if (path === "/auth/second-factor")
        body = { enabled: true, confirmed_at: null, recovery_codes_left: 9 };
      if (path === "/identity/sessions" || path === "/identity/devices")
        body = { items: [], total: 0, next_cursor: null, has_more: false };
      if (path === "/identity/members")
        body = [
          { ...member(account.id, "Olga", role), email: account.email },
          member("m2", "Ben", role === "owner" ? "admin" : "owner"),
          member("m3", "Cleo", "member"),
        ];
      if (path === "/identity/workspace/transfer-ownership") {
        if (request.postDataJSON().code) role = "admin";
        else {
          status = 403;
          body = {
            detail: {
              code: "second_factor_code_required",
              message: "Enter a code from your authenticator app.",
            },
          };
        }
      }
      if (path === "/auth/delete-account") {
        if (request.method() === "POST") {
          signedIn = false;
          return route.fulfill({ status: 204 });
        }
        body = {
          owned_workspaces:
            role === "owner"
              ? [{ id: "w1", name: "Home", administrators: 1 }]
              : [],
          workspaces: ["Home"],
          app_passwords: 1,
          devices: 2,
        };
      }
      await route.fulfill({ status, json: body });
    });

    await page.goto("/account");
    await page.getByRole("button", { name: "Delete account" }).click();
    await expect(page.getByText("You own Home.")).toBeVisible();
    await page
      .getByText("You own Home.")
      .screenshot({ path: testInfo.outputPath(`blocked-${width}.png`) });
    await page.getByRole("link", { name: "People & access" }).last().click();

    await page.getByText("People & roles").scrollIntoViewIfNeeded();
    await page.screenshot({ path: testInfo.outputPath(`owner-${width}.png`) });
    await page.getByRole("button", { name: "Make owner" }).click();
    await page
      .getByRole("textbox", { name: "Your password" })
      .fill("correct horse");
    await page.getByRole("button", { name: "Hand over" }).click();
    await expect(page.getByLabel(/^Code from/)).toBeFocused();
    await page.screenshot({ path: testInfo.outputPath(`hand-${width}.png`) });
    await noViolations(page);
    await page.getByLabel(/^Code from/).fill("123456");
    await page.keyboard.press("Enter");
    await expect(page.getByText("Ben is the owner now.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Make owner" })).toHaveCount(
      0,
    );
    await page.getByText("People & roles").scrollIntoViewIfNeeded();
    await page.screenshot({ path: testInfo.outputPath(`people-${width}.png`) });

    await page.goto("/account");
    await page.getByRole("button", { name: "Delete account" }).click();
    await expect(page.getByRole("dialog")).toContainText(
      "2 devices and 1 app password",
    );
    await page.getByLabel(/^Type owner@/).fill("owner@example.test");
    await page
      .getByRole("textbox", { name: "Your password" })
      .fill("correct horse");
    await page.screenshot({ path: testInfo.outputPath(`delete-${width}.png`) });
    await noViolations(page);
    await page.getByRole("button", { name: "Delete my account" }).click();
    await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  });
}
