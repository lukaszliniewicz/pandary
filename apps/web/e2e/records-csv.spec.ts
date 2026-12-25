import { expect, test } from "@playwright/test";
import type { AttributeDefinition } from "../src/lib/api/types";
import { expectNoSeriousViolations } from "./accessibilityChecks";

const kind = {
  id: "kind-thing",
  key: "thing",
  display_name: "Thing",
  icon: null,
  suggests_children: false,
  label_by_default: false,
  usually_portable: true,
  is_structural: false,
};
const definitions = [
  ["purchase_price", "Purchase price", 45],
  ["colour", "Colour", 20],
  ["serial_number", "Serial number", 30],
].map(
  ([key, display_name, display_priority]) =>
    ({
      id: `definition-${key}`,
      key,
      revision: 1,
      display_name,
      value_type: "text",
      value_schema: {},
      display_priority,
      facetable: true,
      searchable: true,
      applicable_kind_keys: ["thing"],
      retired_at: null,
    }) as unknown as AttributeDefinition,
);

for (const width of [1280, 390]) {
  test(`The records found are exported to CSV at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 844 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("**/api/v1/**", async (route) => {
      const path = new URL(route.request().url()).pathname;
      let body: unknown = [];
      if (path === "/api/v1/auth/me")
        body = {
          account_id: "member",
          workspace_id: "workspace",
          session_id: "session",
          device_id: null,
          role: "member",
          client_kind: "web",
          expires_at: "2027-10-01T00:00:00Z",
          account: {
            id: "member",
            email: "member@example.test",
            display_name: "Test member",
            must_change_password: false,
          },
          workspace: { id: "workspace", name: "Workshop", slug: "workshop" },
        };
      if (path === "/api/v1/health") body = { status: "ok" };
      if (path === "/api/v1/locations/tree") body = { nodes: [], loose: [] };
      if (path === "/api/v1/metadata/attribute-definitions") body = definitions;
      if (path === "/api/v1/catalogue")
        body = {
          query: "lamp",
          requested_mode: "hybrid",
          applied_mode: "hybrid",
          semantic_state: "ready",
          semantic_model_revision_id: null,
          semantic_detail: null,
          results: [
            {
              id: "019fc000-0000-7000-8000-000000000030",
              parent_id: null,
              kind,
              title: "Desk lamp",
              description: null,
              record_state: "ready",
              version: 1,
              breadcrumb: [],
              representative_media_id: null,
              matched_media_id: null,
              taxonomy_paths: [],
              attributes: {},
              attribute_units: {},
              tags: [],
              bibliographic: {},
              score: 1,
              match_reasons: [],
              created_at: "2026-10-01T00:00:00Z",
              updated_at: "2026-10-01T00:00:00Z",
            },
          ],
          limit: 48,
          offset: 0,
          has_more: false,
        };
      await route.fulfill({ json: body });
    });

    await page.goto("/catalogue?q=lamp&search_mode=hybrid&scope=everything");
    await page.getByRole("button", { name: "Export CSV" }).click();
    const dialog = page.getByRole("dialog", {
      name: "Export to a spreadsheet",
    });
    await expect(dialog.getByText(/what a Words search finds/)).toBeVisible();
    await dialog.getByRole("radio", { name: "Only the ones I choose" }).check();
    await dialog.getByRole("checkbox", { name: "Purchase price" }).check();
    await expectNoSeriousViolations(page, "CSV dialog");
    await page.screenshot({ path: testInfo.outputPath(`csv-${width}.png`) });

    const starting = page.waitForEvent("download");
    await dialog.getByRole("link", { name: "Download CSV" }).click();
    const url = new URL((await starting).url());
    expect(url.pathname + url.search).toBe(
      "/api/v1/export/records.csv?q=lamp&scope=everything&properties=purchase_price",
    );
    await expect(dialog).toBeHidden();
    await expect(page.getByText(/downloading the CSV/)).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath(`list-${width}.png`) });
    expect(errors).toEqual([]);
  });
}
