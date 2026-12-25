import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const deleted = (id: number, name: string | null, purgeAfter: string) => ({
  node_id: `019fc000-0000-7000-8000-00000000002${id}`,
  display_name: name,
  version: 2,
  deleted_at: "2026-11-20T10:00:00Z",
  purge_after: purgeAfter,
});

async function noViolations(page: Page): Promise<void> {
  const report = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21aa"])
    .analyze();
  expect(report.violations).toEqual([]);
}

for (const width of [1280, 390]) {
  test(`deletes from Trash for good at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 860 });
    let trash = [
      deleted(1, "Red toolbox", "2099-01-01T10:00:00Z"),
      deleted(2, "Grandmother's sewing machine", "2026-12-20T10:00:00Z"),
      deleted(3, null, "2026-12-20T10:00:00Z"),
    ];
    let polls = 0;
    await page.route("**/api/v1/**", (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname.replace("/api/v1", "");
      const answer = (json: unknown, status = 200) =>
        route.fulfill({ status, json });
      if (path === "/auth/me")
        return answer({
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
            display_name: "Olga",
            must_change_password: false,
          },
          workspace: {
            id: "019fc000-0000-7000-8000-000000000011",
            name: "Home",
            slug: "home",
          },
        });
      if (path === "/health") return answer({ status: "ok" });
      if (path === "/nodes/deleted")
        return answer({
          items: trash,
          total: trash.length,
          next_cursor: null,
          has_more: false,
        });
      if (path === "/trash/settings")
        return answer({ auto_empty: false, grace_days: 30 });
      if (path === "/trash/erasure-preview") {
        const all = "all" in (request.postDataJSON() as object);
        return answer({
          records: all ? trash.length : 1,
          photos: all ? 7 : 2,
          notes: 1,
          documents: all ? 1 : 0,
          bytes: all ? 31_400_000 : 6_200_000,
          kept_shared: 1,
          blocked: all ? 1 : 0,
          digest: "d",
        });
      }
      if (path === "/trash/erasures") {
        const body = request.postDataJSON() as { node_ids?: string[] };
        if (!body.node_ids) {
          polls = 1;
          return answer({ job_id: "job" }, 202);
        }
        trash = trash.filter((row) => !body.node_ids?.includes(row.node_id));
        return answer({ erasure_id: "one", records: 1 });
      }
      if (path === "/trash/erasures/current") {
        if (!polls) return answer(null);
        if (polls++ < 2) return answer({ state: "running", done: 1, total: 2 });
        polls = 0;
        trash = [];
        return answer(null);
      }
      return answer([]);
    });

    await page.goto("/catalogue/deleted");
    await expect(page.getByText("Red toolbox")).toBeVisible();
    await expect(
      page.getByText(/Delete permanently after 30 days/),
    ).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath(`trash-${width}.png`) });
    await noViolations(page);

    await page
      .getByRole("button", { name: "Delete Red toolbox permanently" })
      .click();
    await expect(
      page.getByText(/deletes it with 2 photos and 1 note/),
    ).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath(`one-${width}.png`) });
    await noViolations(page);
    await page.getByRole("button", { name: "Delete permanently" }).click();
    await expect(page.getByText("Red toolbox")).toHaveCount(0);

    await page.getByRole("button", { name: "Empty Trash" }).click();
    await expect(
      page.getByText(/deletes 2 records with 7 photos/),
    ).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath(`all-${width}.png`) });
    await page
      .getByRole("button", { name: "Delete 2 records permanently" })
      .click();
    await expect(page.getByText(/1\s+of 2 records/)).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath(`busy-${width}.png`) });
    await expect(page.getByText("No deleted items")).toBeVisible();
  });
}
