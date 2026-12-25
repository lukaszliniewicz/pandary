import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const kind = {
  id: "kind-item",
  key: "item",
  display_name: "Thing",
  icon: null,
  suggests_children: false,
  label_by_default: false,
  usually_portable: true,
  is_structural: false,
};
const titles = [
  "Cast-iron casserole",
  "Whetstone, two grits",
  "Copper measuring jug",
  "Hand-cranked coffee grinder",
  "Enamel colander",
  "Bread knife with olive handle",
];

type Command = {
  op: string;
  node: string;
  value?: unknown;
  only_if_empty?: boolean;
  expected_version?: number;
};

for (const width of [1280, 390]) {
  test(`changes selected records only after a preview at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 860 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    // Colours somebody confirmed; the third record has only a suggestion.
    const colours: Record<string, string> = { "row-0": "blue", "row-1": "red" };
    const suggested = new Set(["row-2"]);
    const versions: Record<string, number> = {};
    const saved: Command[][] = [];

    await page.route("**/api/v1/**", async (route) => {
      const url = new URL(route.request().url());
      const path = url.pathname;
      let body: unknown = [];
      if (path === "/api/v1/auth/me")
        body = {
          account_id: "019fc000-0000-7000-8000-000000000010",
          workspace_id: "019fc000-0000-7000-8000-000000000011",
          session_id: "019fc000-0000-7000-8000-000000000012",
          device_id: null,
          role: "owner",
          client_kind: "web",
          expires_at: "2027-10-01T00:00:00Z",
          account: {
            id: "019fc000-0000-7000-8000-000000000010",
            email: "owner@example.test",
            display_name: "Test owner",
            must_change_password: false,
          },
          workspace: {
            id: "019fc000-0000-7000-8000-000000000011",
            name: "Workshop",
            slug: "workshop",
          },
        };
      if (path === "/api/v1/health") body = { status: "ok" };
      if (path === "/api/v1/review")
        body = { proposals: [], affected_record_count: 0 };
      if (path === "/api/v1/jobs") body = { jobs: [] };
      if (path === "/api/v1/nodes/kinds") body = [kind];
      if (path === "/api/v1/locations/tree") body = { nodes: [], roots: [] };
      if (path === "/api/v1/metadata/categories")
        body = [
          { id: "kitchen", stable_key: "kitchen", full_path: ["Kitchen"] },
        ];
      if (path === "/api/v1/metadata/attribute-definitions")
        body = [
          {
            id: "colour",
            key: "colour",
            display_name: "Colour",
            value_type: "text",
            revision: 1,
            value_schema: {},
            facetable: true,
            searchable: true,
            display_priority: 0,
            search_weight: 1,
            applicable_kind_keys: ["item"],
            is_system: false,
            retired_at: null,
            mutation_pin_supported: true,
          },
        ];
      if (path === "/api/v1/catalogue")
        body = {
          query: null,
          requested_mode: "lexical",
          applied_mode: "lexical",
          semantic_state: "not_requested",
          semantic_model_revision_id: null,
          semantic_detail: null,
          results: titles.map((title, index) => ({
            id: `row-${index}`,
            parent_id: null,
            kind,
            title,
            description: null,
            record_state: "ready",
            version: versions[`row-${index}`] ?? 1,
            breadcrumb: [],
            representative_media_id: null,
            matched_media_id: null,
            taxonomy_paths: [],
            attributes: { colour: colours[`row-${index}`] ?? null },
            tags: [],
            bibliographic: {},
            score: 1,
            match_reasons: [],
            created_at: "2026-10-01T00:00:00Z",
            updated_at: "2026-10-01T00:00:00Z",
          })),
          limit: 48,
          offset: 0,
          has_more: false,
        };
      if (path === "/api/v1/catalogue/commands") {
        const batch = route.request().postDataJSON() as {
          dry_run: boolean;
          commands: Command[];
        };
        const results = batch.commands.map((command, index) => {
          const current = colours[command.node];
          const same = current === command.value;
          const kept = Boolean(current && !same && command.only_if_empty);
          return {
            index,
            op: command.op,
            node_id: command.node,
            changed: !same && !kept,
            summary: "",
            kept_confirmed: kept,
            replaced_confirmed: Boolean(current && !same && !kept),
            replaced_suggestion: suggested.has(command.node),
          };
        });
        body = {
          operation_id: "op",
          dry_run: batch.dry_run,
          applied: !batch.dry_run,
          results,
          nodes: batch.commands.map(({ node }) => ({
            id: node,
            version: (versions[node] ?? 1) + 1,
            previous_version: versions[node] ?? 1,
          })),
        };
        if (!batch.dry_run) {
          saved.push(batch.commands);
          for (const { node, value } of batch.commands) {
            colours[node] = String(value);
            versions[node] = (versions[node] ?? 1) + 1;
          }
        }
      }
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    });

    await page.goto("/catalogue");
    await expect(page.locator(".result-card")).toHaveCount(titles.length);
    await page.getByRole("button", { name: "Select", exact: true }).click();
    await page.getByRole("button", { name: "Select all 6" }).click();
    await expect(page.getByText("6 selected")).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath(`bar-${width}.png`) });

    const edit = page.getByRole("button", { name: "Edit…" });
    await edit.click();
    const dialog = page.getByRole("dialog", { name: "Edit 6 records" });
    await page.screenshot({ path: testInfo.outputPath(`empty-${width}.png`) });
    await dialog.getByRole("button", { name: "Property" }).click();
    await dialog.getByRole("combobox", { name: "Property" }).selectOption({
      label: "Colour",
    });
    await dialog.getByRole("textbox", { name: "Colour" }).fill("red");
    // Enter previews; it never saves.
    await page.keyboard.press("Enter");
    await expect(
      dialog.getByRole("button", { name: "Change 4 records" }),
    ).toBeEnabled();
    await expect(dialog).toContainText("1 already has it");
    await expect(dialog).toContainText("“Cast-iron casserole”");
    await page.screenshot({
      path: testInfo.outputPath(`preview-${width}.png`),
    });
    const { violations } = await new AxeBuilder({ page })
      .include(".bulk-dialog")
      .analyze();
    expect(violations).toEqual([]);

    await dialog
      .getByRole("checkbox", { name: "Replace confirmed values too" })
      .check();
    const confirm = dialog.getByRole("button", { name: "Change 5 records" });
    await expect(confirm).toBeEnabled();
    await expect(dialog).toContainText("loses a confirmed value");
    await page.screenshot({
      path: testInfo.outputPath(`replace-${width}.png`),
    });
    expect(saved).toHaveLength(0);

    await confirm.click();
    await expect(dialog).toHaveCount(0);
    await expect(page.getByText("Changed 5 records.")).toBeVisible();
    // The selection stays for the next change, and the button has focus again.
    await expect(page.getByText("6 selected")).toBeVisible();
    await expect(edit).toBeFocused();
    expect(saved).toHaveLength(1);
    expect(saved[0]!.map(({ node }) => node)).toEqual([
      "row-0",
      "row-2",
      "row-3",
      "row-4",
      "row-5",
    ]);
    expect(saved[0]!.every((command) => command.expected_version === 1)).toBe(
      true,
    );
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
