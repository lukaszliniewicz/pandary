import { expect, test } from "@playwright/test";
import type { AttributeDefinition } from "../src/lib/api/types";

const initial: AttributeDefinition = {
  id: "definition-r2",
  key: "battery_chemistry",
  revision: 2,
  display_name: "Battery chemistry",
  value_type: "enum",
  value_schema: { enum: ["Li-ion", "NiMH"] },
  facetable: true,
  searchable: true,
  display_priority: 80,
  search_weight: 1.5,
  applicable_kind_keys: ["item"],
  is_system: false,
  retired_at: null,
  mutation_pin_supported: true,
};
for (const width of [1280, 390]) {
  test(`Property revision recovery and modal lifetime at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    let rows = [
      initial,
      {
        ...initial,
        id: "definition-r1",
        revision: 1,
        display_name: "Battery type",
        retired_at: "2026-08-13T10:00:00Z",
      },
    ];
    const writes: Array<{ path: string; body: Record<string, unknown> }> = [];
    let failRead = false;
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      let body: unknown = [];
      if (path === "/api/v1/auth/me")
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
      if (path === "/api/v1/health") body = { status: "ok" };
      if (path === "/api/v1/meta")
        body = {
          name: "Pandary",
          descriptor: "A directory for physical things",
          api_version: "v1",
          python_target: "3.14",
        };
      if (path === "/api/v1/ready")
        body = { status: "ready", checks: { database: "ok", migration: "ok" } };
      if (path === "/api/v1/nodes/kinds")
        body = [
          {
            id: "kind-item",
            key: "item",
            display_name: "Thing",
            icon: null,
            suggests_children: false,
            label_by_default: true,
            usually_portable: true,
            is_structural: false,
          },
        ];
      if (path === "/api/v1/metadata/attribute-definitions/manage") {
        if (failRead) {
          failRead = false;
          await route.fulfill({
            status: 503,
            json: { detail: "Managed property list unavailable" },
          });
          return;
        }
        body = rows;
      }
      if (
        request.method() === "POST" &&
        path.startsWith("/api/v1/metadata/attribute-definitions/")
      ) {
        const submitted = request.postDataJSON() as Record<string, unknown>;
        writes.push({ path, body: submitted });
        const target = rows.find((row) => path.includes(`/${row.id}/`));
        if (!target) throw new Error(`Missing mock target: ${path}`);
        expect(submitted.expected_revision).toBe(target.revision);
        if (path.endsWith("/revisions")) {
          const successor: AttributeDefinition = {
            ...target,
            id: `definition-r${target.revision + 1}`,
            revision: target.revision + 1,
            display_name: String(submitted.display_name),
            value_schema: submitted.value_schema as Record<string, unknown>,
          };
          rows = [
            successor,
            ...rows.map((row) =>
              row.id === target.id
                ? { ...row, retired_at: "2026-10-06T12:00:00Z" }
                : row,
            ),
          ];
          if (writes.length === 1) {
            await route.abort("failed");
            return;
          }
          failRead = true;
          await route.fulfill({ status: 201, json: successor });
          return;
        }
        if (path.endsWith("/retire")) {
          rows = rows.map((row) =>
            row.id === target.id
              ? { ...row, retired_at: "2026-10-06T12:01:00Z" }
              : row,
          );
          await route.abort("failed");
          return;
        }
        if (path.endsWith("/restore")) {
          rows = rows.map((row) => ({
            ...row,
            retired_at:
              row.id === target.id
                ? null
                : (row.retired_at ?? "2026-10-06T12:02:00Z"),
          }));
          await route.fulfill({
            json: rows.find((row) => row.id === target.id),
          });
          return;
        }
        throw new Error(`Unexpected property write: ${path}`);
      }
      await route.fulfill({ json: body });
    });
    await page.goto("/settings?tab=Properties");
    const add = page.getByRole("button", { name: "Add property", exact: true });
    await add.click();
    const create = page.getByRole("button", {
      name: "Create property",
      exact: true,
    });
    const name = page.getByLabel("Display name", { exact: true });
    await expect(name).toBeFocused();
    await name.press("Shift+Tab");
    await expect(create).toBeFocused();
    await create.press("Tab");
    await expect(name).toBeFocused();
    await name.fill("Temporary draft");
    await page.getByRole("dialog").press("Escape");
    await expect(add).toBeFocused();
    await add.click();
    await expect(name).toHaveValue("");
    await page.getByRole("button", { name: "Cancel", exact: true }).click();

    await page.getByRole("button", { name: "Edit as successor" }).click();
    await expect(page.getByLabel("Canonical key")).toBeDisabled();
    await expect(page.getByLabel("Value type")).toBeDisabled();
    await name.fill("Cell chemistry");
    await page.screenshot({
      path: testInfo.outputPath(`successor-form-${width}.png`),
      fullPage: true,
    });
    await page.getByRole("button", { name: "Create successor" }).click();
    await expect(
      page.getByText(/Could not confirm the property change/),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Create successor" }),
    ).toBeDisabled();
    await page.getByRole("button", { name: "Refresh properties" }).click();
    await expect(
      page.getByRole("button", { name: "Refresh properties" }),
    ).toBeEnabled();
    await expect(page.getByRole("dialog")).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Create successor" }),
    ).toBeDisabled();
    await expect(
      page.getByText(/Could not confirm the property change/),
    ).toBeVisible();
    expect(writes).toHaveLength(1);
    await page.screenshot({
      path: testInfo.outputPath(`uncertain-successor-${width}.png`),
      fullPage: true,
    });
    await page
      .getByRole("button", { name: "Close and review properties" })
      .click();
    await expect(
      page.getByText(/This does not confirm the earlier request/),
    ).toBeVisible();
    await expect(add).toBeDisabled();
    await page.getByText("Revision history", { exact: true }).click();
    await expect(
      page.getByText("r2 · Battery chemistry · retired", { exact: true }),
    ).toBeVisible();
    await page.getByRole("button", { name: "Finish review" }).click();
    await page.getByRole("button", { name: "Edit as successor" }).click();
    await expect(
      page.getByRole("heading", { name: "Create successor to r3" }),
    ).toBeVisible();
    await name.fill("Cell chemistry reviewed");
    await page.getByRole("button", { name: "Create successor" }).click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(
      page.getByText(
        /saved as a new revision. The property list could not be refreshed/,
      ),
    ).toBeVisible();
    await expect(add).toBeDisabled();
    expect(writes).toHaveLength(2);
    expect(writes[1].path).toContain("/definition-r3/revisions");
    await page.getByRole("button", { name: "Dismiss", exact: true }).click();
    await page.screenshot({
      path: testInfo.outputPath(`committed-refresh-${width}.png`),
      fullPage: true,
    });
    await page.getByRole("button", { name: "Refresh properties" }).click();
    await expect(add).toBeEnabled();
    expect(writes).toHaveLength(2);
    const retire = page.getByRole("button", {
      name: "Retire Cell chemistry reviewed",
    });
    page.once("dialog", (dialog) => dialog.dismiss());
    await retire.click();
    expect(writes).toHaveLength(2);
    page.once("dialog", (dialog) => dialog.accept());
    await retire.click();
    await expect(
      page.getByText(/Could not confirm the property change/),
    ).toBeVisible();
    await expect(add).toBeDisabled();
    expect(writes).toHaveLength(3);
    await page.getByRole("button", { name: "Refresh properties" }).click();
    await expect(
      page.getByRole("button", { name: "Finish review" }),
    ).toBeEnabled();
    expect(writes).toHaveLength(3);
    await page.getByRole("button", { name: "Finish review" }).click();
    const history = page.locator(".revision-history");
    await history.locator("summary").click();
    const r3 = history
      .locator(".revision-row")
      .filter({ hasText: "r3 · Cell chemistry · retired" });
    page.once("dialog", (dialog) => dialog.accept());
    await r3.getByRole("button", { name: "Restore this revision" }).click();
    await expect(add).toBeEnabled();
    await expect(
      page.getByRole("button", { name: "Retire Cell chemistry", exact: true }),
    ).toBeEnabled();
    expect(writes).toHaveLength(4);
    expect(writes[3]).toEqual({
      path: "/api/v1/metadata/attribute-definitions/definition-r3/restore",
      body: { expected_revision: 3 },
    });
    await page.getByRole("button", { name: "Dismiss", exact: true }).click();
    expect(errors).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
    await page.screenshot({
      path: testInfo.outputPath(`recovered-history-${width}.png`),
      fullPage: true,
    });
  });
}
