import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const session = {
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
    name: "Home",
    slug: "home",
  },
};
const recoveryCodes = Array.from(
  { length: 10 },
  (_, index) => `${index}ABCD-EFGHJ-KMNPQ-RSTVW`,
);

async function noViolations(page: Page): Promise<void> {
  const report = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21aa"])
    .analyze();
  expect(report.violations).toEqual([]);
}

for (const width of [1280, 390]) {
  test(`turns codes on, then signs in with one at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 860 });
    let signedIn = true;
    let enabled = false;
    const answers: unknown[] = [];
    await page.route("**/pandary-pairing.txt", (route) =>
      route.fulfill({ status: 404, body: "" }),
    );
    await page.route("**/api/v1/**", async (route) => {
      const path = new URL(route.request().url()).pathname.replace(
        "/api/v1",
        "",
      );
      let status = 200;
      let body: unknown = [];
      if (path === "/auth/me") {
        status = signedIn ? 200 : 401;
        body = signedIn ? session : { detail: "Not authenticated" };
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
        body = {
          enabled,
          confirmed_at: enabled ? "2026-12-23T10:00:00Z" : null,
          recovery_codes_left: enabled ? 10 : 0,
        };
      if (path === "/auth/second-factor/setup")
        body = {
          secret: "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
          otpauth_uri:
            "otpauth://totp/Pandary:owner%40example.test?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=Pandary",
        };
      if (path === "/auth/second-factor/confirm") {
        enabled = true;
        body = { recovery_codes: recoveryCodes };
      }
      if (path === "/auth/logout") signedIn = false;
      if (path === "/auth/login") {
        status = 403;
        body = {
          detail: {
            code: "second_factor_required",
            message: "This account asks for a code from an authenticator app.",
            challenge: "signed-challenge",
            expires_in: 300,
          },
        };
      }
      if (path === "/auth/login/second-factor") {
        answers.push(route.request().postDataJSON());
        if (answers.length === 1) {
          status = 401;
          body = {
            detail: {
              code: "second_factor_wrong",
              message: "The code is not valid.",
            },
          };
        } else {
          signedIn = true;
          body = session;
        }
      }
      await route.fulfill({ status, json: body });
    });

    await page.goto("/account");
    await page.getByRole("button", { name: "Turn on" }).click();
    await page.locator("#second-factor-password").fill("correct horse");
    await page.getByRole("button", { name: "Continue" }).click();
    await expect(
      page.getByRole("img", { name: /QR code for an/ }),
    ).toBeVisible();
    await expect(page.getByLabel("Code that the app shows now")).toBeFocused();
    await page.screenshot({ path: testInfo.outputPath(`scan-${width}.png`) });
    await noViolations(page);
    await page.getByLabel("Code that the app shows now").fill("123456");
    await page.keyboard.press("Enter");

    const dialog = page.getByRole("dialog");
    await expect(dialog.getByRole("listitem")).toHaveCount(10);
    await page.screenshot({ path: testInfo.outputPath(`codes-${width}.png`) });
    const download = page.waitForEvent("download");
    await dialog.getByRole("button", { name: "Download" }).click();
    expect((await download).suggestedFilename()).toBe(
      "pandary-recovery-codes.txt",
    );
    await page.keyboard.press("Escape");
    await expect(dialog.getByRole("alert")).toContainText("not shown again");
    await dialog.getByRole("button", { name: "Done" }).click();
    await expect(page.getByText("10 recovery codes are left.")).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`account-${width}.png`),
    });
    await noViolations(page);

    await page
      .getByRole("button", { name: "Sign out on this browser" })
      .click();
    await page.getByLabel("Email").fill("owner@example.test");
    await page.getByLabel("Password", { exact: true }).fill("correct horse");
    await page.getByRole("button", { name: "Sign in" }).click();
    const code = page.getByLabel("Code from the app");
    await expect(code).toBeFocused();
    await code.fill("000000");
    await page.keyboard.press("Enter");
    await expect(page.getByRole("alert")).toContainText("does not work");
    await page.screenshot({
      path: testInfo.outputPath(`sign-in-${width}.png`),
    });
    await noViolations(page);
    await code.fill("123456");
    await page.keyboard.press("Enter");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(code).toBeHidden();
    expect(answers[1]).toMatchObject({
      challenge: "signed-challenge",
      code: "123456",
      client_kind: "web",
    });
  });
}
