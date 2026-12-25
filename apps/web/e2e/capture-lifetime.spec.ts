import { expect, test } from "@playwright/test";

const a = "00000000-0000-4000-8000-000000000001";
const b = "00000000-0000-4000-8000-000000000002";
const image = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j5N8AAAAASUVORK5CYII=",
  "base64",
);
interface Witness {
  held: Array<() => void>;
  stopped: number;
  started: number;
  grant: () => void;
}
for (const width of [1280, 390]) {
  test(`Capture owns staging and late microphone grants at ${width}px`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.addInitScript(() => {
      Object.defineProperty(navigator, "onLine", {
        configurable: true,
        value: false,
      });
      const witness: Witness = {
        held: [],
        stopped: 0,
        started: 0,
        grant: () => undefined,
      };
      Object.assign(window, { captureWitness: witness });
      const transaction = IDBDatabase.prototype.transaction;
      IDBDatabase.prototype.transaction = function (
        this: IDBDatabase,
        ...args: Parameters<IDBDatabase["transaction"]>
      ) {
        const tx = transaction.apply(this, args);
        if (
          this.name === "pandary-offline" &&
          tx.mode === "readwrite" &&
          tx.objectStoreNames.contains("captures")
        ) {
          tx.addEventListener("complete", (event) => {
            event.stopImmediatePropagation();
            witness.held.push(() => tx.oncomplete?.call(tx, event));
          });
        }
        return tx;
      };
      class Recorder {
        static isTypeSupported(mime: string) {
          return mime.startsWith("audio/webm");
        }
        state: RecordingState = "inactive";
        mimeType = "audio/webm";
        ondataavailable: ((event: BlobEvent) => void) | null = null;
        onstop: ((event: Event) => void) | null = null;
        onerror: ((event: Event) => void) | null = null;
        start() {
          this.state = "recording";
          witness.started++;
        }
        stop() {
          this.state = "inactive";
          this.ondataavailable?.({
            data: new Blob(["voice"], { type: "audio/webm" }),
          } as BlobEvent);
          this.onstop?.(new Event("stop"));
        }
      }
      Object.defineProperty(window, "MediaRecorder", {
        configurable: true,
        value: Recorder,
      });
      Object.defineProperty(navigator, "mediaDevices", {
        configurable: true,
        value: {
          getUserMedia: () =>
            new Promise<MediaStream>((resolve) => {
              witness.grant = () =>
                resolve({
                  getTracks: () => [{ stop: () => witness.stopped++ }],
                } as unknown as MediaStream);
            }),
        },
      });
    });
    let workspace = a;
    let batches = 0;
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
      if (path === "/api/v1/locations/tree") {
        expect(request.headers()["x-pandary-workspace-id"]).toBe(workspace);
        body = { nodes: [], roots: [] };
      }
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
      if (path === "/api/v1/ingestion-batches") batches++;
      await route.fulfill({ json: body });
    });
    const witness = () =>
      page.evaluate(() => {
        const w = (window as unknown as { captureWitness: Witness })
          .captureWitness;
        return { held: w.held.length, stopped: w.stopped, started: w.started };
      });
    const release = () =>
      page.evaluate(() =>
        (
          window as unknown as { captureWitness: Witness }
        ).captureWitness.held.shift()?.(),
      );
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
      await page.getByRole("button", { name: "Dismiss", exact: true }).click();
    };
    const shot = async (name: string) => {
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
    await page.goto("/capture");
    await page.getByLabel("Choose evidence files").setInputFiles({
      name: "file.png",
      mimeType: "image/png",
      buffer: image,
    });
    await page.evaluate((base64) => {
      const bytes = Uint8Array.from(atob(base64), (character) =>
        character.charCodeAt(0),
      );
      const files = new DataTransfer();
      files.items.add(new File([bytes], "paste.png", { type: "image/png" }));
      window.dispatchEvent(
        new ClipboardEvent("paste", { clipboardData: files }),
      );
      const dropped = new DataTransfer();
      dropped.items.add(
        new File(["dropped"], "drop.txt", { type: "text/plain" }),
      );
      document
        .querySelector(".drop-zone")!
        .dispatchEvent(
          new DragEvent("drop", { dataTransfer: dropped, bubbles: true }),
        );
    }, image.toString("base64"));
    await expect(
      page.getByRole("button", { name: "Remove paste.png" }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Remove drop.txt" }),
    ).toBeVisible();
    await page.getByLabel("What do you know?").fill("Private Workshop draft");
    await page
      .getByRole("button", { name: "Save with default", exact: true })
      .click();
    await expect.poll(async () => (await witness()).held).toBe(1);
    await expect(page.getByLabel("What do you know?")).toBeDisabled();
    await expect(page.getByLabel("Choose evidence files")).toBeDisabled();
    await expect(
      page.getByRole("button", { name: "Save with default", exact: true }),
    ).toBeDisabled();
    await shot("staging-locked");
    await switchTo("Garage");
    await expect(page.getByLabel("What do you know?")).toHaveValue("");
    await expect(
      page.getByRole("button", { name: "Remove file.png" }),
    ).toHaveCount(0);
    await page.getByLabel("What do you know?").fill("New Garage draft");
    await page
      .getByRole("button", { name: "Save with default", exact: true })
      .click();
    await expect.poll(async () => (await witness()).held).toBe(2);
    await release();
    await expect(page.getByLabel("What do you know?")).toHaveValue(
      "New Garage draft",
    );
    await expect(
      page.getByRole("button", { name: "Save with default", exact: true }),
    ).toBeDisabled();
    await expect(page.locator(".toast.positive")).toHaveCount(0);
    await release();
    await expect(page.getByLabel("What do you know?")).toHaveValue("");
    await expect(
      page.getByText(
        "Saved. Your workspace default will be used if configured.",
        { exact: true },
      ),
    ).toBeVisible();
    await page.getByRole("button", { name: "Dismiss", exact: true }).click();
    await shot("current-save-confirmed");
    await page.getByRole("button", { name: "Voice", exact: true }).click();
    await page
      .getByRole("button", { name: "Record a spoken note", exact: true })
      .click();
    await expect(
      page.getByText("Waiting for microphone…", { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Save with default", exact: true }),
    ).toBeDisabled();
    await shot("permission-pending");
    await switchTo("Workshop");
    await page.evaluate(() =>
      (window as unknown as { captureWitness: Witness }).captureWitness.grant(),
    );
    await expect.poll(async () => (await witness()).stopped).toBe(1);
    expect((await witness()).started).toBe(0);
    await expect(page.getByLabel("What do you know?")).toHaveValue("");
    await expect(page.getByText(/spoken-note-/)).toHaveCount(0);
    await shot("late-grant-discarded");
    await page.getByRole("button", { name: "Voice", exact: true }).click();
    await page
      .getByRole("button", { name: "Record a spoken note", exact: true })
      .click();
    await page.evaluate(() =>
      (window as unknown as { captureWitness: Witness }).captureWitness.grant(),
    );
    await expect(
      page.getByRole("button", { name: "Finish spoken note", exact: true }),
    ).toBeEnabled();
    await expect(
      page.getByRole("button", { name: "Save with default", exact: true }),
    ).toBeDisabled();
    await page
      .getByRole("button", { name: "Finish spoken note", exact: true })
      // Enabled/visible above; continuous pulse prevents a stationary box.
      .click({ force: true });
    await expect(
      page.getByRole("button", { name: /Remove spoken-note-.*\.webm/ }),
    ).toBeVisible();
    await expect.poll(async () => (await witness()).stopped).toBe(2);
    expect((await witness()).started).toBe(1);
    await expect(
      page.getByRole("button", { name: "Save with default", exact: true }),
    ).toBeEnabled();
    await shot("current-recording-finalized");
    expect(batches).toBe(0);
    expect(errors).toEqual([]);
    await expect(page.locator(".toast.danger")).toHaveCount(0);
  });
}
