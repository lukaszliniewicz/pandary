import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { expectAccessibleAtEveryWidth } from "./accessibilityChecks";

const workspace = "00000000-0000-4000-8000-000000000001";
const image = readFileSync(
  new URL("../static/apple-touch-icon.png", import.meta.url),
);

test("a capture the server refuses can be read, retried and discarded", async ({
  page,
}, info) => {
  let batches = 0;
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    let body: unknown = [];
    if (path === "/api/v1/auth/me")
      body = {
        account_id: "account",
        workspace_id: workspace,
        session_id: "session",
        device_id: "device",
        role: "member",
        client_kind: "web",
        expires_at: "2027-01-01T00:00:00Z",
        account: {
          id: "account",
          email: "test@example.test",
          display_name: "Test",
          must_change_password: false,
        },
        workspace: { id: workspace, name: "Workshop", slug: "workshop" },
      };
    if (path === "/api/v1/locations/tree") body = { nodes: [] };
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
    if (path === "/api/v1/ingestion-batches") {
      batches++;
      await route.fulfill({
        status: 422,
        json: { detail: "That place was deleted." },
      });
      return;
    }
    await route.fulfill({ json: body });
  });

  await page.goto("/capture");
  await page.getByRole("button", { name: "Later", exact: true }).click();
  await page.locator('input[type="file"]').setInputFiles({
    name: "evidence.png",
    mimeType: "image/png",
    buffer: image,
  });
  await page.getByLabel("What do you know?").fill("Blue toolbox");
  await page
    .getByRole("button", { name: "Save for later", exact: true })
    .click();

  const refused = page.getByRole("region", {
    name: "1 capture could not be sent",
  });
  await expect(refused).toContainText("Blue toolbox");
  await expect(refused).toContainText("That place was deleted.");
  await expect(refused.locator("img")).toBeVisible();
  await refused.screenshot({
    path: info.outputPath("refused-1280.png"),
    animations: "disabled",
  });
  await expectAccessibleAtEveryWidth(page, "Capture with a refused capture");
  await page.setViewportSize({ width: 390, height: 844 });
  await refused.screenshot({
    path: info.outputPath("refused-390.png"),
    animations: "disabled",
  });

  const before = batches;
  await refused.getByRole("button", { name: "Try again" }).click();
  await expect.poll(() => batches).toBe(before + 1);
  await expect(refused).toContainText("That place was deleted.");

  await refused.getByRole("button", { name: "Discard Blue toolbox" }).click();
  await page.getByRole("button", { name: "Keep it" }).click();
  await expect(refused).toBeVisible();
  await refused.getByRole("button", { name: "Discard Blue toolbox" }).click();
  await page.getByRole("button", { name: "Discard capture" }).click();
  await expect(refused).toHaveCount(0);

  await page.reload();
  await expect(page.getByRole("heading", { name: "Capture" })).toBeVisible();
  await expect(refused).toHaveCount(0);
});
