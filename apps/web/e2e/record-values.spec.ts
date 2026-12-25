import { expect, test } from "@playwright/test";
import type { AttributeDefinition, NodeDetail } from "../src/lib/api/types";

const recordId = "019fc000-0000-7000-8000-000000000046";
const definitions = ["purchase_price", "resale_value"].map((key) => ({
  id: `definition-${key}`,
  key,
  revision: 1,
  display_name: key === "purchase_price" ? "Purchase price" : "Resale value",
  value_type: "json",
  value_schema: {
    type: "object",
    required: ["amount", "currency", "basis"],
    properties: {
      amount: { type: "string" },
      currency: { type: "string" },
      basis: {
        type: "string",
        enum: ["user_provided", "evidence", "estimate"],
      },
    },
  },
  facetable: false,
  searchable: true,
  display_priority: key === "purchase_price" ? 45 : 44,
  search_weight: 1,
  applicable_kind_keys: ["item", "book", "document"],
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
    display_name: "Item",
    icon: null,
    suggests_children: false,
    label_by_default: true,
    usually_portable: true,
    is_structural: false,
  },
  provisional_name: "Field lantern",
  description: "A used, working lantern.",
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
      id: "purchase-value",
      key: "purchase_price",
      display_name: "Purchase price",
      value: { amount: "0.00", currency: "EUR", basis: "user_provided" },
      source_kind: "user",
      confidence: null,
      review_state: "accepted",
    },
  ],
  taxons: [],
  tags: [],
  field_values: [],
  transcript_history_count: 0,
  transcript_history_truncated: false,
  transcript_history: [],
  labels: [],
  book: null,
  lineage_events: [],
  created_at: "2026-10-10",
  updated_at: "2026-10-10",
  archived_at: null,
};

for (const width of [1280, 390]) {
  test(`exact prices and estimate labels at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    let record = structuredClone(detail);
    // A save is one atomic batch, so each entry is one save's commands.
    const saves: Array<Array<Record<string, unknown>>> = [];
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
      if (path === "/api/v1/ready")
        body = { status: "ready", checks: { database: "ok", migration: "ok" } };
      if (path === "/api/v1/meta")
        body = {
          name: "Pandary",
          descriptor: "A directory for physical things",
          api_version: "v1",
          python_target: "3.14",
        };
      if (path === "/api/v1/locations/tree") body = { nodes: [] };
      if (path.endsWith("/contents")) body = { nodes: [] };
      if (path === "/api/v1/transcription/jobs") body = { items: [] };
      if (path === "/api/v1/nodes/kinds") body = [detail.kind];
      if (path === "/api/v1/metadata/attribute-definitions") body = definitions;
      if (path === `/api/v1/nodes/${recordId}`) body = record;
      if (path === "/api/v1/catalogue/commands") {
        const { commands } = request.postDataJSON() as {
          commands: Array<Record<string, unknown>>;
        };
        saves.push(commands);
        for (const command of commands) {
          expect(command.op).toBe("set_property");
          const key = command.key as string;
          record = {
            ...record,
            version: record.version + 1,
            attributes: [
              ...record.attributes.filter((value) => value.key !== key),
              {
                id: `value-${key}`,
                key,
                display_name: definitions.find(
                  (definition) => definition.key === key,
                )!.display_name,
                value: command.value,
                unit: null,
                source_kind: "user",
                confidence: null,
                review_state: "accepted",
              },
            ],
          };
        }
        body = {};
      }
      await route.fulfill({ json: body });
    });
    await page.goto(`/catalogue/${recordId}`);
    await expect(
      page.getByText("0.00 EUR · User-provided", { exact: true }).first(),
    ).toBeVisible();
    await page.getByRole("button", { name: "Edit", exact: true }).click();
    await expect(
      page.getByLabel("Purchase price amount", { exact: true }),
    ).toHaveValue("0.00");
    await expect(
      page
        .getByLabel("Purchase price source basis")
        .getByRole("option", { name: "Estimate", exact: true }),
    ).toHaveCount(0);
    await page
      .getByLabel("Resale value amount", { exact: true })
      .fill("149.90");
    await page
      .getByRole("button", { name: "Save changes", exact: true })
      .click();
    await expect(
      page.getByRole("alert").filter({ hasText: "currency" }).first(),
    ).toBeVisible();
    expect(saves).toEqual([]);
    await page.getByLabel("Resale value currency", { exact: true }).fill("pln");
    await page.getByLabel("Resale value source basis").selectOption("estimate");
    await page.getByLabel("Resale value value date").fill("2026-10-10");
    await page
      .getByLabel("Resale value notes")
      .fill("Approximate, assuming working condition.");
    await page.screenshot({
      path: testInfo.outputPath(`values-editor-${width}.png`),
      fullPage: true,
    });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
    await page
      .getByRole("button", { name: "Save changes", exact: true })
      .click();
    await expect(
      page.getByRole("button", { name: "Edit", exact: true }),
    ).toBeVisible();
    // The untouched purchase price is not sent again.
    expect(saves).toEqual([
      [
        {
          node: recordId,
          op: "set_property",
          key: "resale_value",
          expected_version: detail.version,
          expected_definition_revision: 1,
          value: {
            amount: "149.90",
            currency: "PLN",
            basis: "estimate",
            as_of: "2026-10-10",
            notes: "Approximate, assuming working condition.",
          },
          unit: null,
        },
      ],
    ]);
    await expect(
      page
        .getByText("149.90 PLN · Estimate · 2026-10-10", { exact: true })
        .first(),
    ).toBeVisible();
    await page.reload();
    await expect(
      page
        .getByText("149.90 PLN · Estimate · 2026-10-10", { exact: true })
        .first(),
    ).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`values-readback-${width}.png`),
      fullPage: true,
    });
    expect(errors).toEqual([]);
  });
}
