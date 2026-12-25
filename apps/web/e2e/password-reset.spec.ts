import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

async function noViolations(page: Page): Promise<void> {
  const report = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21aa"])
    .analyze();
  expect(report.violations).toEqual([]);
}

for (const width of [1280, 390]) {
  test(`resets a forgotten password at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 860 });
    await page.route("**/api/v1/**", (route) => {
      const path = new URL(route.request().url()).pathname.replace(
        "/api/v1",
        "",
      );
      if (path === "/auth/status")
        return route.fulfill({
          json: {
            bootstrapped: true,
            bootstrap_token_required: false,
            bootstrap_available: false,
            bootstrap_state: "bootstrapped",
            expires_at: null,
            installation_id: "018f159f-7ce2-7dc1-b15e-4c4f96a20613",
            canonical_origin: "https://pandary.example.test",
            password_reset_available: true,
          },
        });
      if (path === "/auth/verification")
        return route.fulfill({
          json: {
            provider: null,
            required: false,
            turnstile_site_key: null,
            turnstile_action: null,
          },
        });
      if (path === "/auth/password-reset")
        return route.fulfill({ status: 202, json: {} });
      if (path === "/auth/password-reset/confirm")
        return route.fulfill({ status: 204 });
      return route.fulfill({
        status: 401,
        json: { detail: "Not authenticated" },
      });
    });

    await page.goto("/login");
    await expect(
      page.getByRole("heading", { name: "Sign in to Pandary" }),
    ).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath(`login-${width}.png`) });
    await page.getByRole("link", { name: "Forgot your password?" }).click();
    // The sign-in page has an Email field as well.
    await expect(
      page.getByRole("heading", { name: "Reset your password" }),
    ).toBeVisible();
    await page.getByLabel("Email").fill("ann@example.test");
    await page.screenshot({ path: testInfo.outputPath(`ask-${width}.png`) });
    await noViolations(page);
    await page.getByRole("button", { name: "Send the link" }).click();
    await expect(page.getByRole("status")).toContainText("ann@example.test");
    await page.screenshot({ path: testInfo.outputPath(`sent-${width}.png`) });

    await page.goto("/reset-password#token=one-time-token");
    await page
      .getByRole("textbox", { name: "New password" })
      .fill("a much better one");
    expect(page.url()).not.toContain("one-time-token");
    await page.screenshot({ path: testInfo.outputPath(`new-${width}.png`) });
    await noViolations(page);
    await page.getByRole("button", { name: "Save the new password" }).click();
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page).toHaveURL(/\/login$/);
  });
}
