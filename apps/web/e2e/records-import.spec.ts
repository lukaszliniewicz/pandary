import { expect, test } from "@playwright/test";
import type { AttributeDefinition } from "../src/lib/api/types";
import type {
  RecordsImportInspection,
  RecordsImportReport,
} from "../src/lib/recordsImport";
import { expectNoSeriousViolations } from "./accessibilityChecks";

const inspection: RecordsImportInspection = {
  encoding: "utf-8",
  delimiter: ";",
  decimal_comma: true,
  row_count: 3,
  columns: [
    { index: 0, heading: "Item", samples: ["Drill", "Lamp"], target: null },
    {
      index: 1,
      heading: "Location",
      samples: ["House > Garage"],
      target: "place",
    },
    { index: 2, heading: "Bought", samples: ["22/12/2026"], target: null },
    {
      index: 3,
      heading: "Colour",
      samples: ["red", "a rather long description of a colour"],
      target: "property:colour",
    },
  ],
};
const checked: RecordsImportReport = {
  dry_run: true,
  applied: false,
  rows: 3,
  created: 2,
  existing: 1,
  deleted: 0,
  failed: 0,
  warnings: 1,
  new_places: ["House", "House > Garage"],
  new_categories: [],
  new_collections: [],
  new_tags: ["imported 2026-12-22"],
  issues: [
    {
      row: 3,
      level: "warning",
      column: "Item",
      message: "“Lamp” is already in House > Garage. This adds another one.",
    },
    { row: 4, level: "info", column: null, message: "Already here." },
  ],
  issues_truncated: false,
};

for (const width of [1280, 390]) {
  test(`A list is matched, checked and imported at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const runs: string[] = [];
    let rowsAreRight = false;
    await page.route("**/api/v1/**", async (route) => {
      const url = new URL(route.request().url());
      const path = url.pathname;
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
      if (path === "/api/v1/export/workspace/summary")
        body = {
          records: 3,
          archived_records: 0,
          evidence: 0,
          files: 0,
          file_bytes: 0,
        };
      if (path === "/api/v1/metadata/attribute-definitions")
        body = [
          {
            id: "colour",
            key: "colour",
            revision: 1,
            display_name: "Colour",
            value_type: "text",
            value_schema: {},
            display_priority: 1,
            applicable_kind_keys: ["item"],
            retired_at: null,
          } as unknown as AttributeDefinition,
        ];
      if (path === "/api/v1/import/records/inspect") body = inspection;
      if (path === "/api/v1/import/records") {
        const dryRun = url.searchParams.get("dry_run");
        runs.push(dryRun!);
        body = !rowsAreRight
          ? {
              ...checked,
              failed: 1,
              issues: [
                {
                  row: 2,
                  level: "error",
                  column: "Bought",
                  message:
                    "“22/12/2026” is not a date. Use 2026-12-22 or 22.12.2026.",
                },
              ],
            }
          : {
              ...checked,
              dry_run: dryRun === "true",
              applied: dryRun !== "true",
            };
      }
      await route.fulfill({ json: body });
    });

    await page.goto("/settings?tab=Import%20%26%20export");
    await page.getByLabel("CSV file").setInputFiles({
      name: "garage.csv",
      mimeType: "text/csv",
      buffer: Buffer.from("Item;Location;Bought;Colour\n"),
    });
    await expect(page.getByText("garage.csv")).toBeVisible();
    await page
      .getByRole("combobox", { name: /Item/ })
      .selectOption({ label: "Name" });
    await page.getByRole("button", { name: "Check the list" }).click();
    await expect(page.getByText("1 row needs fixing first")).toBeVisible();
    await expect(page.getByRole("button", { name: /^Import \d/ })).toBeHidden();

    rowsAreRight = true;
    await page.getByRole("button", { name: "Check the list" }).click();
    await expect(page.getByText("2 new records")).toBeVisible();
    await expectNoSeriousViolations(page, "record import");
    await page.screenshot({
      path: testInfo.outputPath(`import-${width}.png`),
      fullPage: true,
    });
    await page.getByRole("button", { name: "Import 2 records" }).click();
    await expect(page.getByText("2 records imported")).toBeVisible();
    await expect(page.getByRole("link", { name: "Show them" })).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`imported-${width}.png`),
      fullPage: true,
    });
    expect(runs).toEqual(["true", "true", "false"]);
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
