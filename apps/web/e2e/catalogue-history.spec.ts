import { expect, test } from "@playwright/test";
import type { NodeDetail } from "../src/lib/api/types";

const targetId = "019fc000-0000-7000-8000-000000000020";
const sourceId = "019fc000-0000-7000-8000-000000000021";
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
function detail(id: string, name: string): NodeDetail {
  return {
    id,
    parent_id: null,
    kind,
    provisional_name: name,
    description: null,
    record_state: "active",
    version: 2,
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
    created_at: "2026-08-10T00:00:00Z",
    updated_at: "2026-08-10T00:00:00Z",
    archived_at: null,
  };
}

for (const width of [1280, 390]) {
  test(`history preserves provenance and loads the selected record at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const target = detail(targetId, "Target record");
    const observationId = "00000000-0000-4000-8000-000000000001";
    const generatedId = "00000000-0000-4000-8000-000000000002";
    target.observations = [
      {
        id: observationId,
        kind: "text",
        raw_user_text: "Original captured note",
        barcode_value: null,
        captured_at: "2026-08-10T00:00:00Z",
        received_at: "2026-08-10T00:00:00Z",
        media: [],
      },
    ];
    target.transcript_history_count = 3;
    const generated = {
      id: generatedId,
      observation_id: observationId,
      value: "Generated from the original capture",
      source_kind: "model",
      confidence: 0.8,
      review_state: "accepted",
      stage_run_id: null,
      supersedes_id: null,
      is_current: false,
      created_at: "2026-08-10T00:01:00Z",
      transcript_kind: "generated" as const,
    };
    target.transcript_history = [
      generated,
      {
        ...generated,
        id: "00000000-0000-4000-8000-000000000003",
        observation_id: null,
        value: "Unmatched user correction",
        source_kind: "user",
        confidence: null,
        is_current: true,
        supersedes_id: generatedId,
        transcript_kind: "user_correction",
      },
      {
        ...generated,
        id: "invalid-history-id",
        value: "Malformed entry must not render",
      },
    ];
    target.lineage_events = [
      {
        id: "event-merge",
        event_type: "merge",
        occurred_at: "2026-08-10T00:00:00Z",
        detail: {
          note: "Preserved <script> marker",
          conflicts: [
            null,
            "invalid",
            { key: "colour", target: "blue", sources: ["red"] },
          ],
        },
        members: [
          {
            node_id: sourceId,
            role: "source",
            position: 0,
            snapshot: { kind_key: "thing", title: "Source record", version: 1 },
          },
          {
            node_id: targetId,
            role: "target",
            position: 1,
            snapshot: { kind_key: "thing", title: "Target record", version: 2 },
          },
        ],
      },
    ];
    target.lineage_events[0].members.reverse();
    const source = detail(sourceId, "Source record");
    const reads: string[] = [];
    await page.route("**/api/v1/**", async (route) => {
      const path = new URL(route.request().url()).pathname;
      let body: unknown = [];
      if (path === "/api/v1/auth/me")
        body = {
          account_id: "019fc000-0000-7000-8000-000000000010",
          workspace_id: "019fc000-0000-7000-8000-000000000011",
          session_id: "019fc000-0000-7000-8000-000000000012",
          device_id: null,
          role: "owner",
          client_kind: "web",
          expires_at: "2027-09-28T00:00:00Z",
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
      if (path === "/api/v1/meta")
        body = {
          name: "Pandary",
          descriptor: "A directory for physical things",
          api_version: "v1",
          python_target: "3.14",
        };
      if (path === "/api/v1/ready")
        body = { status: "ready", checks: { database: "ok", migration: "ok" } };
      if (path === `/api/v1/nodes/${targetId}`) {
        reads.push(targetId);
        body = target;
      }
      if (path === `/api/v1/nodes/${sourceId}`) {
        reads.push(sourceId);
        body = source;
      }
      if (path === "/api/v1/locations/tree") body = { nodes: [] };
      if (path.endsWith("/contents")) body = { nodes: [] };
      if (path === "/api/v1/nodes/kinds") body = [kind];
      if (path === "/api/v1/transcription/jobs") body = { items: [] };
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    });
    await page.goto(`/catalogue/${targetId}`);
    await expect(
      page.getByRole("heading", {
        name: "Target record",
        exact: true,
        level: 1,
      }),
    ).toBeVisible();
    await page.getByRole("button", { name: "Evidence · 0" }).click();
    const capture = page.getByRole("region", { name: "Transcript history" });
    await expect(
      capture.getByText("Superseded", { exact: true }),
    ).toBeVisible();
    await expect(
      capture.getByRole("heading", { name: "Generated transcript", level: 4 }),
    ).toBeVisible();
    const unmatched = page.getByRole("region", {
      name: "Transcript provenance",
    });
    await expect(
      unmatched.getByText("Unmatched user correction"),
    ).toBeVisible();
    await expect(unmatched.getByText("Current", { exact: true })).toBeVisible();
    await expect(page.getByText("Malformed entry must not render")).toHaveCount(
      0,
    );
    await expect(
      page.getByText("Transcript provenance is partial."),
    ).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`detail-provenance-${width}.png`),
      fullPage: true,
      animations: "disabled",
    });
    await page
      .getByRole("button", { name: /^History ·/ })
      .click({ timeout: 5000 });
    await expect(page.locator(".lineage-members a").first()).toHaveAttribute(
      "href",
      `/catalogue/${sourceId}`,
    );
    await expect(page.locator(".current-lineage-node")).toHaveAttribute(
      "href",
      `/catalogue/${targetId}`,
    );
    await expect(
      page.getByText("1 preserved conflict", { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByText("Preserved <script> marker", { exact: true }),
    ).toBeVisible();
    await expect(page.locator(".lineage-note script")).toHaveCount(0);
    await page
      .getByText("Review metadata that was deliberately not overwritten")
      .click();
    await expect(page.getByText("Kept: blue", { exact: true })).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`detail-lineage-${width}.png`),
      fullPage: true,
      animations: "disabled",
    });
    await page
      .locator(`.lineage-members a[href='/catalogue/${sourceId}']`)
      .click();
    await expect(page).toHaveURL(new RegExp(`/catalogue/${sourceId}$`));
    await expect(
      page.getByRole("heading", {
        name: "Source record",
        exact: true,
        level: 1,
      }),
    ).toBeVisible({ timeout: 5000 });
    expect(reads).toEqual([targetId, sourceId]);
    await expect(
      page.getByRole("region", { name: "Transcript history" }),
    ).toHaveCount(0);
    expect(errors).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
  });
}
