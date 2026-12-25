import { expect, test } from "@playwright/test";
import {
  catalogue,
  media,
  template,
  profile,
  policy,
} from "./fixtures/printer";

for (const [width, height] of [
  [1280, 900],
  [390, 600],
]) {
  test(`printer partial save resumes without duplicate revisions at ${width}x${height}`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    let templates = [template()];
    let currentProfile = profile();
    let currentPolicy = policy();
    let policyFailed = false;
    const writes: Array<{ path: string; json: Record<string, unknown> }> = [];
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname.replace("/api/v1", "");
      const reads: Record<string, unknown> = {
        "/auth/me": {
          account_id: "owner",
          workspace_id: "workspace",
          session_id: "session",
          device_id: null,
          role: "owner",
          client_kind: "web",
          expires_at: "2027-10-06T00:00:00Z",
          account: {
            id: "owner",
            email: "owner@example.test",
            display_name: "Test owner",
            must_change_password: false,
          },
          workspace: { id: "workspace", name: "Workshop", slug: "workshop" },
        },
        "/health": { status: "ok" },
        "/ready": {
          status: "ready",
          checks: { database: "ok", migration: "ok" },
        },
        "/meta": {
          name: "Pandary",
          descriptor: "A directory for physical things",
          api_version: "v1",
          python_target: "3.14",
        },
        "/review": { proposals: [], affected_record_count: 0 },
        "/printer-catalog": catalogue,
        "/printer-media": media,
        "/print-agents": [],
        "/printer-profiles": [currentProfile],
        "/label-templates": templates,
        "/printing-policy": currentPolicy,
        "/print-jobs": { jobs: [] },
      };
      let body: unknown = reads[path] ?? [];
      let status = 200;
      if (request.method() !== "GET") {
        const json = request.postDataJSON() as Record<string, unknown>;
        writes.push({ path, json });
        if (path === "/label-templates") {
          const created = template({
            id: json.id as string,
            revision: templates.length + 1,
            display_name: json.display_name as string,
            stable_key: json.stable_key as string,
            specification: json.specification as ReturnType<
              typeof template
            >["specification"],
          });
          templates = [...templates, created];
          body = created;
        } else if (path === "/printer-profiles/profile-1") {
          expect(json.expected_version).toBe(currentProfile.version);
          currentProfile = {
            ...currentProfile,
            default_template_key: json.default_template_key as string,
            default_template_revision: json.default_template_revision as number,
            version: currentProfile.version + 1,
          };
          body = currentProfile;
        } else if (path === "/printing-policy") {
          expect(json.expected_version).toBe(currentPolicy.version);
          if (!policyFailed) {
            policyFailed = true;
            status = 503;
            body = { detail: "Printing defaults unavailable" };
          } else {
            currentPolicy = {
              ...currentPolicy,
              ...json,
              version: currentPolicy.version + 1,
            };
            body = currentPolicy;
          }
        } else throw new Error(`Unexpected printer write ${path}`);
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    });
    await page.goto("/settings?tab=Labels%20%26%20printers");
    await expect(
      page.getByRole("button", { name: "Label content" }),
    ).toBeVisible();
    await page.clock.pauseAt(new Date("2026-10-06T12:01:00Z"));
    const qr = page.getByRole("img", { name: "Sample label QR code" });
    await expect(qr).toBeVisible();
    expect(
      await qr.evaluate(
        (node: HTMLImageElement) => node.complete && node.naturalWidth > 0,
      ),
    ).toBe(true);
    await qr.scrollIntoViewIfNeeded();
    await expect(qr).toBeInViewport();
    const svg = await qr.getAttribute("src");
    expect(decodeURIComponent(svg ?? "")).toContain("<svg");
    await page.screenshot({
      path: testInfo.outputPath(`printer-preview-${width}.png`),
      fullPage: true,
    });
    await page.getByRole("button", { name: "Label content" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("Margin (mm)").fill("2.5");
    await dialog.getByLabel("Full location path").check();
    await dialog.getByRole("button", { name: "Create revision" }).click();
    await expect(
      page.getByText("Printing defaults unavailable", { exact: true }),
    ).toBeVisible();
    await expect(dialog.getByLabel("Margin (mm)")).toBeDisabled();
    await expect(dialog.getByLabel("Margin (mm)")).toHaveValue("2.5");
    await expect(dialog.getByText(/Revision 2 is saved/)).toBeVisible();
    const resume = dialog.getByRole("button", { name: "Resume save" });
    await resume.scrollIntoViewIfNeeded();
    await expect(resume).toBeInViewport();
    const resumeBox = await resume.boundingBox();
    const railBox = await page
      .getByLabel("Notifications", { exact: true })
      .boundingBox();
    const dialogBox = await dialog.boundingBox();
    expect(
      resumeBox && railBox && dialogBox
        ? resumeBox.y + resumeBox.height <=
            Math.min(railBox.y, dialogBox.y + dialogBox.height)
        : false,
    ).toBe(true);
    await page.screenshot({
      path: testInfo.outputPath(`printer-recovery-${width}.png`),
      fullPage: true,
    });
    await dialog
      .getByRole("button", { name: "Resume save" })
      .click({ timeout: 1500 });
    await expect(dialog).toBeHidden();
    expect(writes.map((write) => write.path)).toEqual([
      "/label-templates",
      "/printer-profiles/profile-1",
      "/printing-policy",
      "/printing-policy",
    ]);
    expect(templates).toHaveLength(2);
    expect(templates[1].specification).toMatchObject({
      margins_mm: 2.5,
      fields: { breadcrumb: true },
    });
    expect(currentProfile.default_template_revision).toBe(2);
    expect(currentPolicy.default_template_revision).toBe(2);
    await expect(
      page.getByText("Home / Garage / Cabinet 2", { exact: true }),
    ).toBeVisible();
    await qr.scrollIntoViewIfNeeded();
    await expect(qr).toBeInViewport();
    expect(
      await qr.evaluate((node: HTMLImageElement) => node.naturalWidth > 0),
    ).toBe(true);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
    expect(errors).toEqual([]);
    await page.screenshot({
      path: testInfo.outputPath(`printer-saved-${width}.png`),
      fullPage: true,
    });
  });
}
