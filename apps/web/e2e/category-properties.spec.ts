import { expect, test } from "@playwright/test";
import type {
  AttributeDefinition,
  Category,
  NodeDetail,
} from "../src/lib/api/types";

const recordId = "019fc000-0000-7000-8000-000000000045";

const category: Category = {
  id: "electronics",
  parent_id: null,
  stable_key: "electronics",
  display_name: "Electronics",
  full_path: ["Electronics"],
  revision: 4,
  sort_order: 0,
  archived_at: null,
  origin: "seed",
  governance_state: "governed",
};
const definitions: AttributeDefinition[] = [
  {
    id: "manufacturer",
    key: "manufacturer",
    display_name: "Manufacturer",
    value_type: "text",
    value_schema: {},
  },
  {
    id: "capacity",
    key: "storage_capacity",
    display_name: "Storage capacity",
    value_type: "number",
    value_schema: { minimum: 0, units: ["GB", "TB"], default_unit: "GB" },
  },
  {
    id: "serial",
    key: "serial_number",
    display_name: "Serial number",
    value_type: "text",
    value_schema: {},
  },
].map((definition) => ({
  ...definition,
  revision: 1,
  facetable: true,
  searchable: true,
  display_priority: 40,
  search_weight: 1,
  applicable_kind_keys: ["item", "book"],
  is_system: true,
  retired_at: null,
  mutation_pin_supported: true,
})) as AttributeDefinition[];

const detail: NodeDetail = {
  id: recordId,
  parent_id: null,
  kind: {
    id: "kind-item",
    key: "item",
    display_name: "Thing",
    icon: null,
    suggests_children: false,
    label_by_default: true,
    usually_portable: true,
    is_structural: false,
  },
  provisional_name: "Portable drive",
  description: null,
  record_state: "ready",
  version: 4,
  properties: {},
  representative_media_id: null,
  representative_media_source: null,
  crop_derivative_status: null,
  breadcrumb: [],
  direct_child_count: 0,
  observations: [],
  attributes: [
    {
      id: "drive-capacity",
      key: "storage_capacity",
      display_name: "Storage capacity",
      value: 1,
      unit: "TB",
      source_kind: "user",
      confidence: null,
      review_state: "accepted",
    },
  ],
  taxons: [
    {
      id: "drive-category",
      taxon_id: category.id,
      display_name: category.display_name,
      full_path: category.full_path,
      stable_key: category.stable_key,
      origin: category.origin,
      source_kind: "user",
      confidence: null,
      review_state: "accepted",
      governance_state: "governed",
      archived_at: null,
    },
  ],
  tags: [],
  field_values: [],
  transcript_history_count: 0,
  transcript_history_truncated: false,
  transcript_history: [],
  labels: [],
  book: null,
  lineage_events: [],
  created_at: "2026-10-01",
  updated_at: "2026-10-01",
  archived_at: null,
};

for (const width of [1280, 390]) {
  test(`category suggestions and unit settings at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    let properties = definitions.slice(0, 2).map((definition, index) => ({
      definition_id: definition.id,
      key: definition.key,
      display_name: definition.display_name,
      importance: 100 - index,
      inherited: true,
      from_category_id: category.id,
    }));
    let revision = 4;
    let record = structuredClone(detail);
    // A save is one atomic batch, so each entry is one save's commands.
    const saves: Array<Array<Record<string, unknown>>> = [];
    const writes: Array<Record<string, unknown>> = [];
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request(),
        path = new URL(request.url()).pathname;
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
      if (path === "/api/v1/locations/tree") body = { nodes: [] };
      if (path.endsWith("/contents")) body = { nodes: [] };
      if (path === "/api/v1/transcription/jobs") body = { items: [] };
      if (path === `/api/v1/nodes/${recordId}`) body = record;
      if (path === "/api/v1/catalogue/commands") {
        const { commands } = request.postDataJSON() as {
          commands: Array<Record<string, unknown>>;
        };
        saves.push(commands);
        record = {
          ...record,
          attributes: [
            {
              ...record.attributes[0],
              value: commands[0].value,
              unit: commands[0].unit as string,
            },
          ],
          version: record.version + 1,
        };
        body = {};
      }
      if (path === "/api/v1/nodes/kinds")
        body = [
          {
            id: "kind-item",
            key: "item",
            display_name: "Thing",
            suggests_children: false,
            label_by_default: true,
            usually_portable: true,
            is_structural: false,
          },
        ];
      if (path === "/api/v1/metadata/categories")
        body = [{ ...category, revision }];
      if (
        path === "/api/v1/metadata/attribute-definitions" ||
        path.endsWith("/attribute-definitions/manage")
      )
        body = definitions;
      if (path === "/api/v1/metadata/categories/electronics/properties") {
        if (request.method() === "PUT") {
          const submitted = request.postDataJSON() as Record<string, unknown>;
          writes.push(submitted);
          if (writes.length === 1) {
            revision = 5;
            properties = (
              submitted.properties as Array<{
                definition_id: string;
                importance: number;
                inherited: boolean;
              }>
            ).map((field) => ({
              ...field,
              key: definitions.find(
                (definition) => definition.id === field.definition_id,
              )!.key,
              display_name: definitions.find(
                (definition) => definition.id === field.definition_id,
              )!.display_name,
              from_category_id: category.id,
            }));
            await route.abort("failed");
            return;
          }
          expect(submitted).toEqual(writes[0]);
        }
        body = {
          category_id: category.id,
          category_revision: revision,
          properties,
        };
      }
      await route.fulfill({ json: body });
    });
    await page.goto("/settings?tab=Categories");
    const trigger = page
      .getByRole("list", { name: "Category hierarchy" })
      .getByRole("listitem")
      .getByRole("button", { name: "Properties", exact: true });
    await trigger.click();
    const dialog = page.getByRole("dialog");
    const close = dialog.getByRole("button", {
      name: "Close suggested properties",
    });
    // The dialog's layer covers the viewport.
    await expect(dialog.locator("xpath=..")).toHaveCSS("position", "fixed");
    await expect(close).toBeFocused();
    await close.press("Shift+Tab");
    await expect(
      dialog.getByRole("button", { name: "Save suggestions" }),
    ).toBeFocused();
    await dialog
      .getByRole("button", { name: "Move Storage capacity up" })
      .click();
    await dialog.getByRole("checkbox").first().uncheck();
    await page.screenshot({
      path: testInfo.outputPath(`suggestions-${width}.png`),
      fullPage: true,
    });
    await dialog.getByRole("button", { name: "Save suggestions" }).click();
    await expect(dialog.getByRole("alert")).toBeVisible();
    await expect(
      dialog.getByRole("button", { name: "Move Manufacturer up" }),
    ).toBeDisabled();
    await dialog.getByRole("button", { name: "Retry save" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(trigger).toBeFocused();
    await trigger.click();
    await expect(dialog.locator(".suggestion-row strong").first()).toHaveText(
      "Storage capacity",
    );
    await expect(dialog.getByRole("checkbox").first()).not.toBeChecked();
    await dialog.press("Escape");
    await expect(trigger).toBeFocused();
    expect(writes).toHaveLength(2);
    await page.goto("/settings?tab=Properties");
    await page
      .locator(".property-row")
      .filter({ hasText: "Storage capacity" })
      .getByRole("button", { name: "Edit as successor" })
      .click();
    await expect(page.getByLabel("Allowed units")).toHaveValue("GB\nTB");
    await expect(page.getByLabel("Default unit")).toHaveValue("GB");
    await page.screenshot({
      path: testInfo.outputPath(`unit-settings-${width}.png`),
      fullPage: true,
    });
    await page.goto(`/catalogue/${recordId}`);
    await page.getByRole("button", { name: "Edit", exact: true }).click();
    const fields = page.locator(".attribute-fields");
    await expect(fields.locator("label").first()).toContainText(
      "Storage capacity",
    );
    await expect(
      page.getByLabel("Storage capacity unit", { exact: true }),
    ).toHaveValue("TB");
    await expect(page.getByLabel("Serial number", { exact: true })).toHaveCount(
      0,
    );
    await page.getByRole("button", { name: "More properties · 1" }).click();
    await expect(
      page.getByLabel("Serial number", { exact: true }),
    ).toBeVisible();
    await fields.locator('input[type="number"]').fill("2");
    await page.screenshot({
      path: testInfo.outputPath(`record-properties-${width}.png`),
      fullPage: true,
    });
    await page
      .getByRole("button", { name: "Save changes", exact: true })
      .click();
    await expect(
      page.getByRole("button", { name: "Edit", exact: true }),
    ).toBeVisible();
    expect(saves).toEqual([
      [
        {
          node: recordId,
          op: "set_property",
          key: "storage_capacity",
          expected_version: detail.version,
          expected_definition_revision: 1,
          value: 2,
          unit: "TB",
        },
      ],
    ]);
    await expect(page.getByText("2 TB", { exact: true })).toBeVisible();
    expect(errors).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
  });
}
