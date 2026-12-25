import { expect, test } from "@playwright/test";
import type { NodeDetail } from "../src/lib/api/types";
const recordId = "019fc000-0000-7000-8000-000000000040";

const detail: NodeDetail = {
  id: recordId,
  parent_id: null,
  kind: {
    id: "kind-book",
    key: "item",
    display_name: "Item",
    icon: null,
    suggests_children: false,
    label_by_default: false,
    usually_portable: true,
    is_structural: false,
  },
  provisional_name: "Camera",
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

const one = {
  id: "019fc000-0000-7000-8000-000000000051",
  display_name: "Field kit",
  normalized_name: "field kit",
  revision: 1,
  archived_at: null as string | null,
  created_at: "2026-10-01",
  updated_at: "2026-10-01",
  member_count: 3,
};
const two = {
  ...one,
  id: "019fc000-0000-7000-8000-000000000052",
  display_name: "Photography",
  normalized_name: "photography",
};
const old = {
  ...one,
  id: "019fc000-0000-7000-8000-000000000053",
  display_name: "Old project",
  archived_at: "2026-09-01",
};
const placeKind = {
  ...detail.kind,
  id: "place-kind",
  key: "place",
  display_name: "Place",
  icon: "map-pin",
  is_structural: true,
  suggests_children: true,
  usually_portable: false,
  version: 1,
  is_system: true,
  archived_at: null,
};
for (const width of [1280, 390]) {
  test(`Places and membership writes preserve drafts and identity at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const writes: Array<{
      path: string;
      body: Record<string, unknown>;
      key: string | undefined;
    }> = [];
    let current = { ...one };
    let kinds = [placeKind];
    let places: Array<{
      id: string;
      parent_id: null;
      name: string;
      kind: typeof placeKind;
      record_state: string;
      version: number;
      direct_child_count: number;
    }> = [];
    let finishPlace: (() => void) | undefined;
    let membershipAttempts = 0;
    let membershipVersion = 3;
    let memberships = [one, old];
    await page.route("**/pandary-pairing.txt", (route) =>
      route.fulfill({ status: 404, body: "" }),
    );
    await page.route("**/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      const method = request.method();
      const payload =
        method === "GET"
          ? null
          : (request.postDataJSON() as Record<string, unknown>);
      if (payload)
        writes.push({
          path,
          body: payload,
          key: request.headers()["idempotency-key"],
        });
      let body: unknown = [];
      if (path === "/api/v1/auth/me")
        body = {
          account_id: "account-owner",
          workspace_id: "workspace-1",
          session_id: "session-1",
          device_id: null,
          role: "owner",
          client_kind: "web",
          expires_at: "2027-10-01T00:00:00Z",
          account: {
            id: "account-owner",
            email: "owner@example.test",
            display_name: "Test owner",
            must_change_password: false,
          },
          workspace: { id: "workspace-1", name: "Workshop", slug: "workshop" },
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
      if (path === "/api/v1/locations/tree")
        body = { nodes: places, roots: places.map((place) => place.id) };
      if (path === "/api/v1/nodes" && payload) {
        await new Promise<void>((resolve) => {
          finishPlace = resolve;
        });
        places = [
          ...places,
          {
            id: String(payload.id),
            parent_id: null,
            name: String(payload.provisional_name),
            kind: placeKind,
            record_state: "ready",
            version: 1,
            direct_child_count: 0,
          },
        ];
        body = {
          ...detail,
          id: payload.id,
          kind: placeKind,
          provisional_name: payload.provisional_name,
        };
      }
      if (path === "/api/v1/nodes/kinds" && method === "GET")
        body = kinds.filter((kind) => !kind.archived_at);
      if (path === "/api/v1/nodes/kinds/manage") body = kinds;
      if (path === "/api/v1/nodes/kinds" && payload) {
        const kind = {
          ...placeKind,
          id: "custom-type",
          key: String(payload.stable_key),
          display_name: String(payload.display_name),
          is_system: false,
          icon: String(payload.icon ?? ""),
        };
        kinds = [...kinds, kind];
        body = kind;
      }
      if (path === "/api/v1/collections" && method === "GET")
        body = new URL(request.url()).searchParams.has("include_archived")
          ? [current, two, old]
          : [current, two].filter((value) => !value.archived_at);
      if (path === `/api/v1/collections/${one.id}` && payload) {
        current = {
          ...current,
          display_name: String(payload.display_name),
          revision: current.revision + 1,
        };
        body = current;
      }
      if (path === `/api/v1/collections/${one.id}/archive`) {
        current = {
          ...current,
          archived_at: "2026-10-06",
          revision: current.revision + 1,
        };
        body = current;
      }
      if (path === `/api/v1/collections/${one.id}/restore`) {
        current = {
          ...current,
          archived_at: null,
          revision: current.revision + 1,
        };
        body = current;
      }
      if (path.endsWith("/contents")) body = { nodes: [] };
      if (path === "/api/v1/transcription/jobs") body = { items: [] };
      if (path === `/api/v1/nodes/${recordId}`)
        body = {
          ...detail,
          collections: memberships,
          collection_membership_version: membershipVersion,
        };
      if (path === `/api/v1/nodes/${recordId}/collections` && payload) {
        membershipAttempts++;
        if (membershipAttempts === 1) {
          membershipVersion = 4;
          memberships = [one, two, old];
          await route.fulfill({
            status: 503,
            contentType: "application/json",
            body: JSON.stringify({ detail: "Response lost" }),
          });
          return;
        }
        if (membershipAttempts === 3) {
          membershipVersion = 6;
          memberships = [one, old];
          await route.fulfill({
            status: 409,
            contentType: "application/json",
            body: JSON.stringify({
              detail: {
                code: "version_conflict",
                expected_version: 4,
                current_version: 6,
              },
            }),
          });
          return;
        }
        if (membershipAttempts === 4) {
          membershipVersion = 7;
          memberships = [two, old];
        }
        body = {
          node_id: recordId,
          collection_membership_version: membershipVersion,
          collections: memberships.filter((value) => !value.archived_at),
        };
      }
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    });
    await page.goto("/places");
    await page
      .getByRole("button", { name: "Add a place", exact: true })
      .click();
    const placeDialog = page.getByRole("dialog");
    const placeName = placeDialog.getByLabel("Name", { exact: true });
    await expect(placeName).toBeFocused();
    await placeDialog
      .getByRole("button", { name: "Close", exact: true })
      .focus();
    await page.keyboard.press("Shift+Tab");
    await expect(
      placeDialog.getByRole("button", { name: "Create place" }),
    ).toBeFocused();
    await placeName.fill("  Garage  ");
    await placeDialog.getByRole("button", { name: "Create place" }).click();
    await expect(placeName).toBeDisabled();
    await expect(
      placeDialog.getByRole("button", { name: "Cancel" }),
    ).toBeDisabled();
    await expect(placeDialog).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(placeDialog).toBeVisible();
    await placeDialog
      .locator("form")
      .evaluate((form: HTMLFormElement) => form.requestSubmit());
    await expect
      .poll(
        () => writes.filter((write) => write.path === "/api/v1/nodes").length,
      )
      .toBe(1);
    await placeDialog.screenshot({
      path: testInfo.outputPath(`place-pending-${width}.png`),
    });
    finishPlace!();
    await expect(placeDialog).toHaveCount(0);
    await expect(page.getByRole("link", { name: /Garage/ })).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Add a place", exact: true }),
    ).toBeFocused();
    const creation = writes.find((write) => write.path === "/api/v1/nodes")!;
    expect(creation.key).toBe(creation.body.operation_id);
    expect(creation.body.provisional_name).toBe("Garage");
    await page.getByRole("button", { name: "Manage place types" }).click();
    await page.getByRole("button", { name: "Add type" }).click();
    const typeDialog = page.getByRole("dialog", {
      name: "Describe a useful shape",
    });
    await typeDialog.getByLabel("Display name").fill("Field crate");
    await typeDialog.getByLabel("Canonical key").fill("field-crate");
    await typeDialog.screenshot({
      path: testInfo.outputPath(`place-type-${width}.png`),
    });
    await typeDialog.getByRole("button", { name: "Create type" }).click();
    await page
      .getByRole("dialog", { name: "Manage place types" })
      .getByRole("button", { name: "Close", exact: true })
      .click();
    await page.getByRole("tab", { name: "Collections" }).click();
    await page.getByRole("button", { name: "Edit Field kit" }).click();
    const collectionDialog = page.getByRole("dialog", {
      name: "Rename collection",
    });
    await collectionDialog.getByLabel("Name").fill("Camera kit");
    await collectionDialog.getByRole("button", { name: "Save name" }).click();
    await page.getByRole("button", { name: "Archive Camera kit" }).click();
    await page.getByRole("button", { name: "Restore Camera kit" }).click();
    expect(
      writes.find(
        (write) => write.path === `/api/v1/collections/${one.id}/archive`,
      )?.body.expected_revision,
    ).toBe(2);
    expect(
      writes.find(
        (write) => write.path === `/api/v1/collections/${one.id}/restore`,
      )?.body.expected_revision,
    ).toBe(3);
    await page.goto(`/catalogue/${recordId}`);
    await page.getByRole("button", { name: "Edit", exact: true }).click();
    const membership = page.locator(".collection-editor");
    await membership.getByRole("checkbox", { name: /Photography/ }).check();
    await membership.getByRole("button", { name: "Save collections" }).click();
    await expect(
      membership.getByText("Response lost", { exact: true }),
    ).toBeVisible();
    await membership.getByRole("button", { name: "Save collections" }).click();
    await expect(membership.getByText("Membership version 4")).toBeVisible();
    const attempts = writes.filter((write) =>
      write.path.endsWith(`/${recordId}/collections`),
    );
    expect(attempts[1]).toEqual(attempts[0]);
    await membership
      .getByRole("checkbox", { name: /Field kit|Camera kit/ })
      .uncheck();
    await membership.getByRole("button", { name: "Save collections" }).click();
    await expect(
      membership.getByText("This item’s collections changed elsewhere."),
    ).toBeVisible();
    await expect(
      membership.getByRole("checkbox", { name: /Photography/ }),
    ).toBeChecked();
    await membership.screenshot({
      path: testInfo.outputPath(`membership-conflict-${width}.png`),
    });
    await membership.getByRole("button", { name: "Save collections" }).click();
    await expect(membership.getByText("Membership version 7")).toBeVisible();
    const final = writes
      .filter((write) => write.path.endsWith(`/${recordId}/collections`))
      .at(-1)!;
    expect(final.body.expected_membership_version).toBe(6);
    expect(final.body.collection_ids).toEqual([two.id]);
    await expect(
      membership.getByText("Old project", { exact: true }),
    ).toBeVisible();
    expect(errors).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
  });
}
