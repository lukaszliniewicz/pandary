import { expect, test } from "@playwright/test";
import type { NodeDetail } from "../src/lib/api/types";
const recordId = "019fc000-0000-7000-8000-000000000040";

const detail: NodeDetail = {
  id: recordId,
  parent_id: null,
  kind: {
    id: "kind-book",
    key: "book",
    display_name: "Book",
    icon: null,
    suggests_children: false,
    label_by_default: false,
    usually_portable: true,
    is_structural: false,
  },
  provisional_name: "Rough book note",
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
  attributes: [],
  taxons: [],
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
const candidate = {
  title: "Collected essays",
  subtitle: "A selection",
  contributors: [{ name: "A. Author", role: "author" }],
  publisher: "Example Press",
  publication_date: { raw: "2001", year: 2001 },
  identifiers: [{ scheme: "isbn_13", value: "9781234567897" }],
  languages: ["en"],
  page_count: 240,
  description: "Collected writings.",
  subjects: ["History", "History"],
  cover_url: null,
  evidence: {
    source: "open_library",
    source_record_id: "OL123",
    source_url: "https://openlibrary.org/books/OL123",
    retrieved_at: "2026-10-01",
  },
  match_score: 0.9,
};
const edition = {
  id: "edition-new",
  version: 1,
  title: candidate.title,
  subtitle: candidate.subtitle,
  work_title: candidate.title,
  edition_statement: null,
  languages: candidate.languages,
  publisher: candidate.publisher,
  publication_date_text: "2001",
  page_count: 240,
  physical_format: "Paperback",
  series: "Essays",
  series_volume: null,
  description: candidate.description,
  subjects: candidate.subjects,
  contributors: candidate.contributors,
  identifiers: candidate.identifiers,
  cover_references: [],
  metadata_state: "confirmed",
};

const root = {
  id: "category-tools",
  parent_id: null,
  stable_key: "tools",
  display_name: "Tools",
  full_path: ["Tools"],
  revision: 2,
  sort_order: 0,
  archived_at: null,
  origin: "user",
  governance_state: "governed",
};
const child = {
  ...root,
  id: "category-hand-tools",
  parent_id: root.id,
  stable_key: "hand-tools",
  display_name: "Hand tools",
  full_path: ["Tools", "Hand tools"],
};
for (const width of [1280, 390]) {
  test(`book attachment recovery and category editor at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const writes: Array<{ path: string; body: Record<string, unknown> }> = [];
    let bindingAttempts = 0;
    let bound = false;
    let saved = { ...edition };
    let categories = [root, child];
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      if (request.method() !== "GET")
        writes.push({ path, body: request.postDataJSON() });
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
      if (path === "/api/v1/nodes/kinds") body = [detail.kind];
      if (path.endsWith("/contents")) body = { nodes: [] };
      if (path === "/api/v1/transcription/jobs") body = { items: [] };
      if (path === `/api/v1/nodes/${recordId}`)
        body = {
          ...detail,
          version: bound ? 5 : 4,
          book: bound
            ? {
                edition_id: saved.id,
                binding_id: "binding-one",
                work_id: null,
                title: saved.title,
                subtitle: saved.subtitle,
                source_kind: "user",
                review_state: "accepted",
                work_title: saved.work_title,
              }
            : null,
        };
      if (path === "/api/v1/books/lookup")
        body = {
          candidates: [candidate],
          issues: [
            {
              provider: "open_library",
              detail: "Partial fixture results",
              retryable: true,
            },
          ],
        };
      if (path === "/api/v1/books/editions") body = saved;
      if (path === `/api/v1/nodes/${recordId}/book-binding`) {
        if (++bindingAttempts === 1) {
          await route.fulfill({
            status: 503,
            contentType: "application/json",
            body: JSON.stringify({ detail: "Temporary attachment failure" }),
          });
          return;
        }
        bound = true;
        body = { edition_id: saved.id, node_id: recordId };
      }
      if (path === `/api/v1/books/editions/${saved.id}`) {
        if (request.method() === "PATCH")
          saved = {
            ...saved,
            ...request.postDataJSON(),
            version: saved.version + 1,
          };
        body = saved;
      }
      if (path === "/api/v1/metadata/categories") body = categories;
      if (
        path === `/api/v1/metadata/categories/${root.id}` &&
        request.method() === "PATCH"
      ) {
        const patch = request.postDataJSON();
        categories = [
          {
            ...root,
            display_name: patch.display_name,
            full_path: [patch.display_name],
            revision: 3,
          },
          { ...child, full_path: [patch.display_name, "Hand tools"] },
        ];
        body = categories[0];
      }
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    });
    await page.goto(`/catalogue/${recordId}`);
    await page
      .getByRole("button", { name: "Book metadata", exact: true })
      .click();
    await expect(page.getByLabel("Title", { exact: true })).toHaveValue(
      "Rough book note",
    );
    await page.getByRole("button", { name: "Look up" }).click();
    await expect(
      page.getByRole("link", { name: "Evidence", exact: true }),
    ).toHaveAttribute("href", "https://openlibrary.org/books/OL123");
    await page
      .locator(".lookup-card")
      .screenshot({ path: testInfo.outputPath(`book-candidate-${width}.png`) });
    await page.getByRole("button", { name: "Use edition" }).click();
    await expect(
      page.getByRole("button", { name: "Retry attachment" }),
    ).toBeEnabled();
    await page.getByRole("button", { name: "Refresh copy" }).click();
    await expect(
      page.getByText("Copy refreshed. Review it before retrying attachment."),
    ).toBeVisible();
    await page.getByRole("button", { name: "Retry attachment" }).click();
    await page
      .getByRole("button", { name: "Edit bibliographic metadata" })
      .click();
    await expect(page.getByLabel("Title", { exact: true })).toHaveValue(
      "Collected essays",
    );
    await expect(page.getByLabel("Subjects")).toHaveValue("History, History");
    await expect(page.getByLabel("Contributors")).toHaveValue(
      "author | A. Author",
    );
    await expect(page.getByLabel("Identifiers")).toHaveValue(
      "isbn_13 | 9781234567897",
    );
    await expect(page.getByLabel("Languages")).toHaveValue("en");
    await expect(page.getByLabel("Publication year / date")).toHaveValue(
      "2001",
    );
    await page
      .locator(".edition-card")
      .screenshot({ path: testInfo.outputPath(`book-editor-${width}.png`) });
    await page.getByLabel("Title", { exact: true }).fill("Edited essays");
    await page.getByRole("button", { name: "Save edition" }).click();
    await expect(page.locator(".edition-card h2")).toHaveText("Edited essays");
    expect(
      writes.filter((write) => write.path === "/api/v1/books/editions"),
    ).toHaveLength(1);
    expect(
      writes.find(
        (write) => write.path === `/api/v1/books/editions/${edition.id}`,
      )?.body,
    ).toMatchObject({
      expected_version: 1,
      title: "Edited essays",
      subjects: ["History", "History"],
    });
    const editionPatch = writes.find(
      (write) => write.path === `/api/v1/books/editions/${edition.id}`,
    )!.body;
    expect(editionPatch).not.toHaveProperty("identifiers");
    expect(editionPatch).not.toHaveProperty("contributors");
    await page.goto("/settings?tab=Categories");
    const tree = page.getByRole("list", { name: "Category hierarchy" });
    await expect(tree.getByText("Hand tools", { exact: true })).toBeVisible();
    await tree.getByRole("button", { name: "Collapse Tools" }).click();
    await expect(tree.getByText("Hand tools", { exact: true })).toHaveCount(0);
    await tree.getByRole("button", { name: "Expand Tools" }).click();
    const parent = tree
      .getByRole("listitem")
      .filter({ has: page.getByText("Tools", { exact: true }) });
    await parent.getByRole("button", { name: "Edit", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Edit Category" });
    await expect(dialog.getByRole("combobox")).toHaveText("Top level");
    await dialog.screenshot({
      path: testInfo.outputPath(`category-editor-${width}.png`),
    });
    await dialog.getByLabel("Display name").fill("Equipment");
    await dialog
      .getByRole("button", { name: "Save Category", exact: true })
      .click();
    await expect(dialog).toHaveCount(0);
    await expect(tree.getByText("Equipment", { exact: true })).toBeVisible();
    await expect(tree.getByText("Hand tools", { exact: true })).toBeVisible();
    const mutation = writes.find(
      (write) => write.path === `/api/v1/metadata/categories/${root.id}`,
    );
    expect(mutation?.body).toMatchObject({
      expected_revision: 2,
      display_name: "Equipment",
      parent_id: null,
    });
    expect(errors).toEqual([]);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(width);
  });
}
