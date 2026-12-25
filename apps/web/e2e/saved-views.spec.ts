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

type View = {
  id: string;
  name: string;
  query: Record<string, unknown>;
  revision: number;
  missing: { field: string; key: string | null; label: string | null }[];
};

for (const width of [1280, 390]) {
  test(`saves, opens, changes and deletes a view at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 860 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const searches: URLSearchParams[] = [];
    let views: View[] = [
      {
        id: "view-insurance",
        name: "For the insurance",
        query: { search_mode: "lexical", scope: "items", q: "receipt" },
        revision: 1,
        missing: [],
      },
      {
        id: "view-books",
        name: "Books to sell",
        query: { search_mode: "lexical", scope: "items", category_id: "gone" },
        revision: 1,
        missing: [{ field: "category_id", key: null, label: "Old books" }],
      },
    ];

    await page.route("**/api/v1/**", async (route) => {
      const url = new URL(route.request().url());
      const path = url.pathname;
      const method = route.request().method();
      let status = 200;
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
      if (path === "/api/v1/catalogue") {
        searches.push(url.searchParams);
        body = {
          query: null,
          requested_mode: "lexical",
          applied_mode: "lexical",
          semantic_state: "not_requested",
          semantic_model_revision_id: null,
          semantic_detail: null,
          results: [],
          limit: 48,
          offset: 0,
          has_more: false,
        };
      }
      if (path.startsWith("/api/v1/catalogue/views")) {
        const id = path.split("/")[5];
        const json = method === "GET" ? {} : route.request().postDataJSON();
        const before = views.find((view) => view.id === id);
        if (method === "GET") body = { views, limit: 50 };
        else if (method === "DELETE") {
          views = views.filter((view) => view !== before);
          await route.fulfill({ status: 204 });
          return;
        } else {
          const saved: View = {
            id: json.id ?? before!.id,
            name: json.name ?? before!.name,
            query: json.query ?? before!.query,
            revision: (before?.revision ?? 0) + 1,
            missing: [],
          };
          status = before ? 200 : 201;
          views = [...views.filter((view) => view !== before), saved];
          body = saved;
        }
      }
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    });

    await page.goto("/catalogue");
    const row = page.getByRole("region", { name: "Saved views" });
    await expect(row.getByRole("button")).toHaveCount(2);
    await page.screenshot({ path: testInfo.outputPath(`plain-${width}.png`) });

    // A view whose category is gone still filters by it, and says so.
    await row.getByRole("button", { name: /Books to sell/ }).click();
    await expect(page.getByText(/is no longer in use/)).toBeVisible();
    await expect.poll(() => searches.at(-1)?.get("category_id")).toBe("gone");
    await page.screenshot({
      path: testInfo.outputPath(`missing-${width}.png`),
    });

    await row
      .getByRole("button", { name: "For the insurance", exact: true })
      .click();
    await expect.poll(() => searches.at(-1)?.get("q")).toBe("receipt");
    await expect(page.getByText(/is no longer in use/)).toHaveCount(0);

    const search = page.getByRole("textbox", { name: "Search catalogue" });
    await search.fill("invoice");
    await expect(row.getByText("changed")).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`changed-${width}.png`),
    });
    const { violations } = await new AxeBuilder({ page })
      .include(".saved-views")
      .analyze();
    expect(violations).toEqual([]);
    await row.getByRole("button", { name: "Save as new" }).click();
    const dialog = page.getByRole("dialog", { name: "Save this search" });
    await page.screenshot({ path: testInfo.outputPath(`name-${width}.png`) });
    await dialog.getByRole("textbox", { name: "Name" }).fill("Invoices");
    await page.keyboard.press("Enter");
    await expect(dialog).toHaveCount(0);
    const chip = row.getByRole("button", { name: "Invoices", exact: true });
    await expect(chip).toHaveAttribute("aria-pressed", "true");
    expect(views.find((view) => view.name === "Invoices")?.query).toEqual({
      search_mode: "lexical",
      scope: "items",
      q: "invoice",
    });

    // The address alone brings the same view back.
    await page.reload();
    await expect(chip).toHaveAttribute("aria-pressed", "true");
    await row.getByRole("button", { name: "Delete “Invoices”" }).click();
    await page.getByRole("button", { name: "Delete view" }).click();
    await expect(chip).toHaveCount(0);
    // The search stays on screen; only its name is gone.
    await expect(search).toHaveValue("invoice");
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
