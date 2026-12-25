import { expect, test } from "@playwright/test";

for (const width of [1280, 390]) {
  test(`passive profile needs no model at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("**/api/v1/**", async (route) => {
      const path = new URL(route.request().url()).pathname;
      let body: unknown = [];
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
      if (path === "/api/v1/task-contracts")
        body = [
          {
            id: "task-1",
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
          },
        ];
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    });
    await page.goto("/settings?tab=Processing");
    await page
      .getByRole("button", { name: "Advanced processing", exact: true })
      .click();
    await page
      .getByRole("button", { name: "Configure advanced workflow" })
      .click();
    await page
      .getByLabel("Processing mode", { exact: true })
      .selectOption("passive");
    await expect(page.getByLabel("Active role assignment")).toBeDisabled();
    await expect(
      page.getByText(/No model connection is required/),
    ).toBeVisible();
    await expect(
      page.getByRole("checkbox", { name: /Visual identification/ }),
    ).toBeVisible();
    await page.screenshot({
      path: `../../.pandary/task-scratch/passive-profile-${width}.png`,
      fullPage: true,
    });
    expect(errors).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
  });
}
