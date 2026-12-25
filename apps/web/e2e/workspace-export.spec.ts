import { expect, test } from "@playwright/test";
import { expectNoSeriousViolations } from "./accessibilityChecks";

for (const width of [1280, 390]) {
  test(`A full export is sized, chosen and downloaded at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("**/api/v1/**", async (route) => {
      const url = new URL(route.request().url());
      let body: unknown = [];
      if (url.pathname === "/api/v1/auth/me")
        body = {
          account_id: "owner",
          workspace_id: "workspace",
          session_id: "session",
          device_id: null,
          role: "owner",
          client_kind: "web",
          expires_at: "2027-10-01T00:00:00Z",
          account: {
            id: "owner",
            email: "owner@example.test",
            display_name: "Test owner",
            must_change_password: false,
          },
          workspace: { id: "workspace", name: "Workshop", slug: "workshop" },
        };
      if (url.pathname === "/api/v1/health") body = { status: "ok" };
      if (url.pathname === "/api/v1/export/workspace/summary")
        body = {
          records: 391,
          archived_records: 1,
          evidence: 639,
          files: 639,
          file_bytes: 2_522_000_000,
        };
      await route.fulfill({ json: body });
    });

    await page.goto("/settings?tab=Import%20%26%20export");
    await expect(
      page.getByText("391 records, 1 of them archived"),
    ).toBeVisible();
    await expect(page.getByText(/639 files, about 2\.5 GB/)).toBeVisible();
    await expectNoSeriousViolations(page, "workspace export");
    await page.screenshot({
      path: testInfo.outputPath(`workspace-export-${width}.png`),
      fullPage: true,
    });

    await page.getByRole("radio", { name: /Records, notes and text/ }).check();
    // Playwright cannot answer a download link's own request, so this checks what
    // the browser asks for; the server tests cover the file itself.
    const starting = page.waitForEvent("download");
    await page.getByRole("link", { name: "Download" }).click();
    const download = new URL((await starting).url());
    expect(download.pathname + download.search).toBe(
      "/api/v1/export/workspace?files=false",
    );
    await expect(page.getByText(/Your browser is downloading/)).toBeVisible();
    expect(
      await page.evaluate(
        () =>
          document.documentElement.scrollWidth <=
          document.documentElement.clientWidth,
      ),
    ).toBe(true);
    expect(errors).toEqual([]);
  });
}
