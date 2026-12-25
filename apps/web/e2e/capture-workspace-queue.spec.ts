import { createHash } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

const imageBytes = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j5N8AAAAASUVORK5CYII=",
  "base64",
);
const digest = createHash("sha256").update(imageBytes).digest("hex");
const uploadId = "00000000-0000-4000-8000-000000000122";
interface StoredCapture {
  id: string;
  workspaceId: string;
  operationId: string;
  entryId: string;
  nodeId: string;
  files: Array<{ uploadId: string; blob: Blob }>;
}
async function queued(page: Page) {
  return page.evaluate(async () => {
    const request = indexedDB.open("pandary-offline", 1);
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    try {
      const rows = await new Promise<StoredCapture[]>((resolve, reject) => {
        const read = db
          .transaction("captures", "readonly")
          .objectStore("captures")
          .getAll();
        read.onsuccess = () => resolve(read.result as StoredCapture[]);
        read.onerror = () => reject(read.error);
      });
      return rows.map((row) => ({
        id: row.id,
        workspaceId: row.workspaceId,
        operationId: row.operationId,
        entryId: row.entryId,
        nodeId: row.nodeId,
        uploads: row.files.map((file) => file.uploadId),
        sizes: row.files.map((file) => file.blob.size),
      }));
    } finally {
      db.close();
    }
  });
}
for (const width of [1280, 390]) {
  test(`native IndexedDB capture stays in its workspace at ${width}px`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() =>
      Object.defineProperty(navigator, "onLine", {
        configurable: true,
        value: false,
      }),
    );
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    let workspace = "00000000-0000-4000-8000-000000000001";
    const a = workspace,
      b = "00000000-0000-4000-8000-000000000002";
    let batches = 0,
      manifests = 0,
      uploads = 0,
      release!: () => void;
    let rejectedOldRequest = false;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const requests: Array<{ key: string; workspace: string; body: unknown }> =
      [];
    let manifest: {
      client_upload_id: string;
      ingestion_entry_id: string;
      expected_sha256: string;
      expected_size: number;
    };
    const session = () => ({
      account_id: "account",
      workspace_id: workspace,
      session_id: `session-${workspace}`,
      device_id: `device-${workspace}`,
      role: "member",
      client_kind: "web",
      expires_at: "2027-01-01T00:00:00Z",
      account: {
        id: "account",
        email: "test@example.test",
        display_name: "Test",
        must_change_password: false,
      },
      workspace: {
        id: workspace,
        name: workspace === a ? "Workshop" : "Garage",
        slug: workspace === a ? "workshop" : "garage",
      },
    });
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request(),
        path = new URL(request.url()).pathname;
      let body: unknown = [];
      if (path === "/api/v1/auth/me") body = session();
      if (path === "/api/v1/identity/workspaces")
        body = [a, b].map((id) => ({
          id,
          name: id === a ? "Workshop" : "Garage",
          slug: id === a ? "workshop" : "garage",
          role: "member",
          membership_id: `member-${id}`,
          membership_version: 1,
          current: id === workspace,
        }));
      if (path === "/api/v1/auth/switch-workspace") {
        workspace = request.postDataJSON().workspace_id;
        body = { ...session(), csrf_token: null };
      }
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
        const payload = request.postDataJSON();
        requests.push({
          key: request.headers()["idempotency-key"],
          workspace: request.headers()["x-pandary-workspace-id"],
          body: payload,
        });
        if (batches === 1) await gate;
        if (request.headers()["x-pandary-workspace-id"] !== workspace) {
          rejectedOldRequest = true;
          await route.fulfill({
            status: 409,
            json: {
              detail: {
                code: "workspace_context_mismatch",
                message: "Workspace changed",
              },
            },
          });
          return;
        }
        expect(workspace).toBe(a);
        body = {
          id: payload.id,
          client_operation_id: payload.client_operation_id,
          entries: payload.entries,
        };
      }
      if (path === "/api/v1/media/uploads") {
        manifests++;
        expect(workspace).toBe(a);
        expect(request.headers()["x-pandary-workspace-id"]).toBe(a);
        manifest = request.postDataJSON();
        expect(manifest.expected_sha256).toBe(digest);
        expect(manifest.expected_size).toBe(imageBytes.length);
        body = {
          id: uploadId,
          ...manifest,
          status: "pending",
          committed_size: 0,
          upload_url: `/api/v1/media/uploads/${uploadId}`,
        };
      }
      if (path === `/api/v1/media/uploads/${uploadId}`) {
        uploads++;
        expect(workspace).toBe(a);
        expect(request.headers()["x-pandary-workspace-id"]).toBe(a);
        expect(request.postDataBuffer()).toEqual(imageBytes);
        body = {
          id: uploadId,
          ...manifest,
          status: "committed",
          committed_size: imageBytes.length,
          upload_url: null,
        };
      }
      await route.fulfill({ json: body });
    });
    const capture = async (name: string) => {
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      await page.screenshot({
        path: info.outputPath(`${name}-${width}.png`),
        fullPage: true,
      });
    };
    const switchTo = async (name: "Garage" | "Workshop") => {
      if (width === 390)
        await page.getByRole("button", { name: "Open navigation" }).click();
      await page.getByLabel("Choose workspace").click();
      await page
        .getByRole("button", {
          name: new RegExp(`${name} ${name.toLowerCase()}`),
        })
        .click();
      await expect(page.getByLabel("Choose workspace")).toContainText(name);
      if (width === 390)
        await expect(page.locator(".sidebar")).not.toHaveClass(/\bopen\b/);
      await page.getByRole("button", { name: "Dismiss", exact: true }).click();
    };
    await page.goto("/capture");
    await page.getByRole("button", { name: "Later", exact: true }).click();
    await page.locator('input[type="file"]').setInputFiles({
      name: "evidence.png",
      mimeType: "image/png",
      buffer: imageBytes,
    });
    await page.getByLabel("What do you know?").fill("Workspace A evidence");
    await page
      .getByRole("button", { name: "Save for later", exact: true })
      .click();
    await expect(
      page.getByText("Saved without AI. You can process it later.", {
        exact: true,
      }),
    ).toBeVisible();
    await page.getByRole("button", { name: "Dismiss", exact: true }).click();
    await expect.poll(async () => (await queued(page)).length).toBe(1);
    const staged = (await queued(page))[0]!;
    expect(staged.workspaceId).toBe(a);
    expect(staged.sizes).toEqual([imageBytes.length]);
    expect(batches).toBe(0);
    await capture("saved-offline");
    await page.evaluate(() => {
      Object.defineProperty(navigator, "onLine", {
        configurable: true,
        value: true,
      });
      window.dispatchEvent(new Event("online"));
    });
    await expect.poll(() => batches).toBe(1);
    await switchTo("Garage");
    release();
    await expect.poll(() => rejectedOldRequest).toBe(true);
    await expect.poll(async () => (await queued(page)).length).toBe(1);
    expect(manifests).toBe(0);
    expect(uploads).toBe(0);
    expect(batches).toBe(1);
    expect(await queued(page)).toEqual([staged]);
    await capture("other-workspace-paused");
    await switchTo("Workshop");
    await expect.poll(async () => (await queued(page)).length).toBe(0);
    expect(batches).toBe(2);
    expect(manifests).toBe(1);
    expect(uploads).toBe(1);
    expect(requests[1]).toEqual(requests[0]);
    expect(requests[0]?.key).toBe(staged.operationId);
    expect(manifest!.client_upload_id).toBe(staged.uploads[0]);
    expect(manifest!.ingestion_entry_id).toBe(staged.entryId);
    await capture("confirmed-original-workspace");
    expect(errors).toEqual([]);
    await expect(page.locator(".toast.danger")).toHaveCount(0);
  });
}
