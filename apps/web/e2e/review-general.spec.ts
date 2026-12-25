import { expect, test } from "@playwright/test";
import type {
  DeferredReviewCapture,
  ReviewProposal,
  NodeReclassificationView,
} from "../src/lib/api/types";
import { expectAccessibleAtEveryWidth } from "./accessibilityChecks";

const session = {
  account_id: "review-test-account",
  workspace_id: "review-test-workspace",
  session_id: "review-test-session",
  device_id: null,
  role: "member",
  client_kind: "web",
  expires_at: "2035-01-01T00:00:00Z",
  account: {
    id: "review-test-account",
    email: "review@example.test",
    display_name: "Review tester",
    must_change_password: false,
  },
  workspace: {
    id: "review-test-workspace",
    name: "Review test",
    slug: "review-test",
  },
};

function proposal(
  id: string,
  fieldKey: string,
  subjectType: ReviewProposal["subject_type"] = "field",
): ReviewProposal {
  return {
    id,
    node_id: "node-1",
    node_title: "Test record",
    node_kind: "thing",
    representative_media_id: null,
    subject_type: subjectType,
    field_key: fieldKey,
    value: fieldKey,
    value_type: "text",
    value_schema: {},
    previous_value: null,
    source_kind: "model",
    confidence: 0.9,
    evidence_note: null,
    evidence_media: [],
    created_at: "2026-08-12T10:00:00Z",
  };
}

function deferredCapture(
  id: string,
  overrides: Partial<DeferredReviewCapture> = {},
): DeferredReviewCapture {
  return {
    node_id: `node-${id}`,
    observation_id: `observation-${id}`,
    node_title: `Unclassified photo ${id}`,
    node_kind: "item",
    node_created_at: "2026-08-12T10:00:00Z",
    node_version: 1,
    observed_at: "2026-08-12T10:00:00Z",
    received_at: "2026-08-12T10:00:01Z",
    raw_user_text: "The original captured note",
    barcode_value: null,
    media: [
      {
        media_asset_id: `media-${id}`,
        mime_type: "image/jpeg",
        role: "original",
        position: 0,
        content_url: `/api/v1/media/assets/media-${id}`,
      },
    ],
    processing_run: null,
    ...overrides,
  };
}

function reclassification(
  id: string,
  overrides: Partial<NodeReclassificationView> = {},
): NodeReclassificationView {
  return {
    id,
    node_id: `node-${id}`,
    source_observation_id: `observation-${id}`,
    source_processing_run_id: null,
    processing_run_id: `run-${id}`,
    profile_revision_id: "profile-revision-1",
    state: "proposed",
    correction_note: "This is a Bluetooth printer, not a power bank.",
    evidence_media: [
      {
        media_asset_id: `media-${id}`,
        mime_type: "image/jpeg",
        role: "original",
        position: 0,
        content_url: `/media/${id}`,
      },
    ],
    baseline_node_version: 4,
    baseline_snapshot: {
      node: {
        provisional_name: "Portable Power Bank",
        description: "White battery pack",
      },
      attributes: [{ key: "colour", value: "white" }],
      taxonomy: [{ display_name: "Electronics" }],
      tags: [{ name: "battery" }],
    },
    candidate_snapshot: {
      proposed_values: {
        title: { value: "Bluetooth receipt printer" },
        description: "Small thermal printer",
        attributes: [
          { key: "colour", value: "white" },
          { key: "connection", value: "Bluetooth" },
        ],
        tags: ["thermal", "bluetooth"],
      },
      present: {
        field_keys: ["title", "description"],
        attribute_keys: ["colour", "connection"],
        tag_names: ["thermal", "bluetooth"],
      },
    },
    validation_report: {},
    failure_code: null,
    failure_detail: null,
    version: 1,
    created_at: "2026-08-12T10:00:00Z",
    updated_at: "2026-08-12T10:00:00Z",
    reused: false,
    node_title: "Portable Power Bank",
    node_kind: "item",
    representative_media_id: `media-${id}`,
    representative_media_url: `/media/${id}`,
    ...overrides,
  };
}

test("General Review preserves proposal edits, deferred focus and correction overrides", async ({
  page,
}, testInfo) => {
  let suggestions = [
    { ...proposal("proposal-one", "title"), value: "Suggested title" },
  ];
  let captures = [deferredCapture("one"), deferredCapture("two")];
  let candidate = reclassification("one", {
    evidence_media: [
      {
        media_asset_id: "media-correction",
        mime_type: "image/svg+xml",
        role: "original",
        position: 0,
        content_url: "/api/v1/media/assets/media-correction",
      },
    ],
    representative_media_url: "/api/v1/media/assets/media-correction",
  });
  const writes: Array<{ path: string; body: Record<string, unknown> }> = [];
  const errors: string[] = [];
  const unhandled: string[] = [];
  const ownershipWarnings: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => {
    if (/ownership_invalid|hydration_/i.test(message.text()))
      ownershipWarnings.push(message.text());
  });
  page.on("dialog", (dialog) => dialog.accept());
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    let body: unknown;
    if (path === "/api/v1/auth/me") body = session;
    else if (path === "/api/v1/health") body = { status: "ok" };
    else if (path === "/api/v1/identity/workspaces")
      body = [
        {
          ...session.workspace,
          role: "member",
          membership_id: "review-test-membership",
          membership_version: 1,
          current: true,
        },
      ];
    else if (path === "/api/v1/review")
      body = {
        proposals: suggestions,
        affected_record_count: suggestions.length ? 1 : 0,
      };
    else if (path === "/api/v1/review/captures") body = { captures };
    else if (path === "/api/v1/reclassifications")
      body = { reclassifications: [candidate], next_cursor: null };
    else if (path === "/api/v1/review/decisions") {
      const payload = request.postDataJSON() as Record<string, unknown>;
      expect(request.method()).toBe("POST");
      expect(payload).toEqual({
        operation_id: expect.any(String),
        actions: [
          {
            proposal_id: "proposal-one",
            subject_type: "field",
            decision: "edit",
            edited_value: "Reviewed title",
            note: null,
          },
        ],
      });
      writes.push({ path, body: payload });
      suggestions = [];
      body = {
        operation_id: payload.operation_id,
        decided: 1,
        affected_node_ids: ["node-1"],
      };
    } else if (path === "/api/v1/nodes/node-one/process") {
      const payload = request.postDataJSON() as Record<string, unknown>;
      expect(request.method()).toBe("POST");
      expect(payload).toEqual({
        idempotency_key: expect.any(String),
        observation_id: "observation-one",
        context_note: "Blue toolbox",
      });
      writes.push({ path, body: payload });
      captures = captures.slice(1);
      body = {
        run_id: "run-one",
        state: "runnable",
        profile_revision_id: "profile-one",
        observation_id: "observation-one",
        reused: false,
      };
    } else if (path === "/api/v1/reclassifications/one/decision") {
      const payload = request.postDataJSON() as Record<string, unknown>;
      expect(request.method()).toBe("POST");
      expect(payload).toEqual({
        operation_id: expect.any(String),
        expected_version: 1,
        decision: "accept",
        overrides: { fields: { title: "Bluetooth printer" } },
        note: "Photo checked",
      });
      writes.push({ path, body: payload });
      candidate = { ...candidate, state: "accepted", version: 2 };
      body = candidate;
    } else if (path === "/api/v1/requests") {
      body = { items: [] };
    } else if (path.startsWith("/api/v1/media/assets/")) {
      return route.fulfill({
        status: 200,
        contentType: "image/svg+xml",
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300"><rect width="400" height="300" fill="#4f6f85"/><text x="30" y="150" fill="white">Original evidence</text></svg>',
      });
    } else {
      unhandled.push(`${request.method()} ${path}`);
      return route.fulfill({
        status: 501,
        contentType: "application/json",
        body: JSON.stringify({ detail: `Unmocked ${path}` }),
      });
    }
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });
  async function captureLayout(name: string) {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.screenshot({
      path: testInfo.outputPath(`general-${name}-desktop.png`),
      fullPage: true,
      animations: "disabled",
    });
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.locator(".sidebar")).not.toBeInViewport();
    await page.screenshot({
      path: testInfo.outputPath(`general-${name}-mobile.png`),
      fullPage: true,
      animations: "disabled",
    });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
    await page.setViewportSize({ width: 1280, height: 800 });
    await expectAccessibleAtEveryWidth(page, `Review ${name}`);
  }

  await page.goto("/review");
  const proposalCard = page.locator(".record-group");
  await expect(proposalCard).toContainText("Suggested title");
  await captureLayout("proposals");
  await proposalCard
    .getByRole("button", { name: "Edit title suggestion" })
    .click();
  await proposalCard
    .getByRole("textbox", { name: "Edit title value" })
    .fill("Reviewed title");
  await proposalCard.getByRole("button", { name: "Save & accept" }).click();
  await expect(
    page.getByRole("heading", { name: "Nothing needs your attention" }),
  ).toBeVisible();

  await page.getByRole("button", { name: "To classify", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Unclassified photo one" }),
  ).toBeVisible();
  await captureLayout("captures");
  await page
    .getByRole("textbox", { name: /Add context for classification/ })
    .fill("  Blue toolbox  ");
  await page.getByRole("button", { name: "Classify & next" }).click();
  await expect(
    page.getByRole("heading", { name: "Unclassified photo two" }),
  ).toBeFocused();
  await expect(
    page.getByRole("textbox", { name: /Add context for classification/ }),
  ).toHaveValue("");

  await page.getByRole("button", { name: "Corrections", exact: true }).click();
  const correction = page.getByRole("region", {
    name: "Reviewer overrides for Portable Power Bank",
  });
  await expect(correction).toBeVisible();
  await captureLayout("corrections");
  await correction
    .getByRole("textbox", { name: "Title", exact: true })
    .fill("Bluetooth printer");
  await correction
    .getByRole("textbox", { name: /Review note/ })
    .fill("  Photo checked  ");
  await page.getByRole("button", { name: "To classify", exact: true }).click();
  await page.getByRole("button", { name: "Corrections", exact: true }).click();
  await expect(
    correction.getByRole("textbox", { name: "Title", exact: true }),
  ).toHaveValue("Bluetooth printer");
  await correction.getByRole("button", { name: "Accept correction" }).click();
  await expect(
    page.getByText("Accepted corrections stay under All as review history."),
  ).toBeVisible();
  expect(writes).toHaveLength(3);
  expect(unhandled).toEqual([]);
  expect(errors).toEqual([]);
  expect(ownershipWarnings).toEqual([]);
});
