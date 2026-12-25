import { expect, test } from "@playwright/test";
import type { DocumentRevision, NodeDetail } from "../src/lib/api/types";

const nodeId = "019fc000-0000-7000-8000-000000000091";
const revisionId = "019fc000-0000-7000-8000-000000000092";
const revision: DocumentRevision = {
  id: revisionId,
  node_id: nodeId,
  supersedes_id: null,
  stage_run_id: null,
  source_kind: "model",
  review_state: "proposed",
  is_current: true,
  completeness: "complete",
  created_at: "2026-10-10T12:00:00Z",
  source_digest: "a".repeat(64),
  recipe: "pandary.document-html.v1",
  page_count: 2,
  source_manifest: [
    {
      page_id: "page-one",
      observation_id: "observation",
      media_asset_id: "original",
      original_sha256: "a".repeat(64),
      position: 0,
    },
    {
      page_id: "page-two",
      observation_id: "observation",
      media_asset_id: "original-two",
      original_sha256: "b".repeat(64),
      position: 1,
    },
  ],
  metadata: {
    total: { value: "120.00", source_page_ids: ["page-one"] },
    currency: { value: "PLN", source_page_ids: ["page-one"] },
  },
  pages: [
    {
      page_id: "page-one",
      status: "readable",
      html: '<h1>Invoice 2048</h1><table><tr><th colspan="2">Services</th></tr><tr><td>Consultation</td><td>120.00 PLN</td></tr></table><script>top.document.body.dataset.compromised="yes"</script><img src="https://document-leak.example.test/pixel">',
      markdown: "Invoice 2048",
      plain_text: "Invoice 2048 Services Consultation 120.00 PLN",
      uncertainties: [],
    },
    {
      page_id: "page-two",
      status: "readable",
      html: "<p>Payment reference LATEPAGE-9.</p>",
      markdown: "Payment reference LATEPAGE-9.",
      plain_text: "Payment reference LATEPAGE-9.",
      uncertainties: ["Handwritten date is unclear."],
    },
  ],
  plain_text: "Invoice 2048\nPayment reference LATEPAGE-9.",
};
function detail(current: DocumentRevision = revision): NodeDetail {
  return {
    id: nodeId,
    parent_id: null,
    kind: {
      id: "kind-document",
      key: "document",
      display_name: "Document",
      icon: "file-text",
      suggests_children: false,
      label_by_default: false,
      usually_portable: true,
      is_structural: false,
    },
    provisional_name: "Invoice 2048",
    description: null,
    record_state: "needs_review",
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
    created_at: "2026-10-10",
    updated_at: "2026-10-10",
    archived_at: null,
    document: {
      current,
      revisions: [{ ...current, pages: [], plain_text: "" }],
      pending_revisions:
        current.review_state === "proposed"
          ? [{ ...current, pages: [], plain_text: "" }]
          : [],
    },
  };
}

for (const width of [1280, 390]) {
  test(`Document reading and durable correction retry at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const requests: Array<{
      body: Record<string, unknown>;
      key: string | undefined;
    }> = [];
    const leaks: string[] = [];
    await page.route("https://document-leak.example.test/**", async (route) => {
      // A CSP-blocked request can emit a Playwright request event; it must not
      // reach the browser's network route or an external server.
      leaks.push(route.request().url());
      await route.abort();
    });
    let correctionAttempts = 0;
    let current = revision;
    await page.route("**/pandary-pairing.txt", (route) =>
      route.fulfill({ status: 404, body: "" }),
    );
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
            display_name: "Owner",
            must_change_password: false,
          },
          workspace: { id: "workspace", name: "Documents", slug: "documents" },
        };
      if (path === "/api/v1/health") body = { status: "ok" };
      if (path === "/api/v1/locations/tree") body = { nodes: [], roots: [] };
      if (path.endsWith("/contents")) body = { nodes: [] };
      if (path === "/api/v1/nodes/kinds") body = [detail().kind];
      if (path === `/api/v1/nodes/${nodeId}`) body = detail(current);
      if (
        path === `/api/v1/nodes/${nodeId}/document-revisions` &&
        request.method() === "POST"
      ) {
        requests.push({
          body: request.postDataJSON() as Record<string, unknown>,
          key: request.headers()["idempotency-key"],
        });
        correctionAttempts++;
        if (correctionAttempts === 1) {
          await route.abort("failed");
          return;
        }
        const payload = request.postDataJSON().payload as {
          pages: DocumentRevision["pages"];
          metadata: DocumentRevision["metadata"];
        };
        current = {
          ...revision,
          id: "019fc000-0000-7000-8000-000000000093",
          supersedes_id: revision.id,
          source_kind: "user",
          review_state: "edited",
          pages: payload.pages.map((page) => ({
            ...page,
            markdown: page.html,
            plain_text: page.html,
          })),
          metadata: payload.metadata,
        };
        body = current;
      }
      await route.fulfill({ json: body });
    });
    await page.goto(`/catalogue/${nodeId}`);
    const documentPanel = page.getByRole("region", { name: "Document pages" });
    await expect(documentPanel).toBeVisible();
    const frame = page.frameLocator('iframe[title="Document page 1"]');
    await expect(
      frame.getByRole("heading", { name: "Invoice 2048" }),
    ).toBeVisible();
    await expect(frame.locator('th[colspan="2"]')).toHaveText("Services");
    await expect(
      page
        .frameLocator('iframe[title="Document page 2"]')
        .getByText("Payment reference LATEPAGE-9."),
    ).toBeVisible();
    await expect(
      documentPanel.getByText("Handwritten date is unclear."),
    ).toBeVisible();
    expect(leaks).toEqual([]);
    expect(
      await page.locator("body").getAttribute("data-compromised"),
    ).toBeNull();
    await expect(
      documentPanel.getByRole("link", { name: "Original 1" }),
    ).toHaveAttribute("href", /original/);
    await page
      .locator('iframe[title="Document page 2"]')
      .scrollIntoViewIfNeeded();
    await page
      .frameLocator('iframe[title="Document page 2"]')
      .getByText("Payment reference LATEPAGE-9.")
      .screenshot({
        path: testInfo.outputPath(`document-last-page-text-${width}.png`),
      });
    await page.screenshot({
      path: testInfo.outputPath(`document-last-page-${width}.png`),
    });
    await documentPanel
      .getByRole("heading", { name: "Document", exact: true })
      .scrollIntoViewIfNeeded();
    await page.screenshot({
      path: testInfo.outputPath(`document-${width}.png`),
      fullPage: true,
    });
    await documentPanel
      .getByRole("button", { name: "Correct text or page order" })
      .click();
    await documentPanel
      .getByRole("textbox", { name: "HTML for page 2" })
      .fill("<p>Corrected payment reference.</p>");
    await documentPanel
      .getByRole("textbox", { name: "Currency as printed" })
      .fill("EUR");
    await documentPanel.getByRole("button", { name: "Move page 2 up" }).click();
    await documentPanel
      .getByRole("button", { name: "Save corrected revision" })
      .click();
    await expect(
      documentPanel.getByRole("button", { name: "Retry the same request" }),
    ).toBeVisible();
    await documentPanel
      .getByRole("button", { name: "Retry the same request" })
      .click();
    await expect(documentPanel.getByRole("status")).toHaveText(
      "Document revision saved.",
    );
    await expect(
      page
        .frameLocator('iframe[title="Document page 1"]')
        .getByText("Corrected payment reference."),
    ).toBeVisible();
    expect(leaks).toEqual([]);
    expect(requests).toHaveLength(2);
    expect(requests[1]).toEqual(requests[0]);
    const payload = requests[0].body.payload as {
      pages: Array<{ page_id: string; html: string }>;
      metadata: Record<string, { value: string; source_page_ids: string[] }>;
    };
    expect(payload.pages[0]).toMatchObject({
      page_id: "page-two",
      html: "<p>Corrected payment reference.</p>",
    });
    expect(payload.metadata.currency).toEqual({
      value: "EUR",
      source_page_ids: ["page-one"],
    });
    await page
      .locator('iframe[title="Document page 1"]')
      .scrollIntoViewIfNeeded();
    await page.screenshot({
      path: testInfo.outputPath(`document-corrected-${width}.png`),
    });
  });
}
