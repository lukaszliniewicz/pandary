import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

test.setTimeout(60_000);
const sensorId = "019fc000-0000-7000-8000-000000000061";
const picture = (colour: string) =>
  `<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300"><rect width="100%" height="100%" fill="${colour}"/><rect x="60" y="100" width="180" height="100" rx="12" fill="#ffffff66"/></svg>`;
const kind = {
  id: "kind-item",
  key: "item",
  display_name: "Item",
  icon: null,
  suggests_children: false,
  label_by_default: true,
  usually_portable: true,
  is_structural: false,
};
const room = {
  id: "room",
  name: "Living room",
  kind_key: "room",
  code: null,
};
const box = { id: "box", name: "Electronics 1", kind_key: "box", code: "12" };
const sensor = {
  id: sensorId,
  parent_id: "room",
  kind,
  provisional_name: "Temperature sensor",
  description: "Reports to the kitchen display every five minutes.",
  record_state: "ready",
  version: 4,
  properties: {},
  representative_media_id: null,
  representative_media_source: null,
  crop_derivative_status: null,
  breadcrumb: [
    room,
    { id: sensorId, name: "Temperature sensor", kind_key: "item", code: "31" },
  ],
  code: "31",
  direct_child_count: 3,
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
};
const part = (id: string, title: string, colour: string) => ({
  id,
  title,
  kind_key: "item",
  code: null,
  version: 3,
  representative_media_id: colour,
  part_count: 0,
  fitted_at: "2026-12-24T09:00:00Z",
  kept_before: { id: "box", title: "Electronics 1" },
});
const result = (id: string, title: string, values: object = {}) => ({
  id,
  parent_id: "box",
  kind,
  title,
  description: null,
  record_state: "ready",
  version: 2,
  breadcrumb: [box, { id, name: title, kind_key: "item", code: null }],
  representative_media_id: id,
  matched_media_id: null,
  taxonomy_paths: [],
  attributes: {},
  tags: [],
  bibliographic: {},
  score: 1,
  match_reasons: [],
  created_at: "2026-10-10",
  updated_at: "2026-10-10",
  ...values,
});
const results = [
  result("esp32", "ESP32 development board", { quantity: 8 }),
  result("bmp280", "BMP280 pressure sensor"),
  result("dht22", "DHT22 temperature and humidity sensor", {
    is_part: true,
    parent_id: sensorId,
    breadcrumb: [
      ...sensor.breadcrumb,
      { id: "dht22", name: "DHT22", kind_key: "item", code: null },
    ],
  }),
];
type Command = Record<string, unknown> & { op: string };

async function open(page: Page, saved: Command[][]): Promise<void> {
  let parts = [
    part("esp", "ESP32 development board", "38618c"),
    part("dht", "DHT22 temperature and humidity sensor", "8c5a38"),
    part("bmp", "BMP180 pressure sensor", "4b7a4f"),
  ];
  const earlier: object[] = [];
  let archived: string | null = null;
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace("/api/v1", "");
    if (path.startsWith("/media/assets/"))
      return route.fulfill({
        contentType: "image/svg+xml",
        body: picture(`#${/[0-9a-f]{6}/.exec(path)?.[0] ?? "6b5b8c"}`),
      });
    let body: unknown = [];
    if (path === "/auth/me")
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
        workspace: { id: "workspace", name: "Home", slug: "home" },
      };
    if (path === "/health") body = { status: "ok" };
    if (path === "/review")
      body = { proposals: [], affected_record_count: 0, pending_count: 0 };
    if (path === "/jobs") body = { jobs: [] };
    if (path.endsWith("/contents"))
      body = { nodes: [], total: 0, limit: 50, offset: 0, has_more: false };
    if (path === "/locations/tree")
      body = {
        nodes: [room, box].map((place) => ({
          ...place,
          kind: { ...kind, key: place.kind_key, is_structural: true },
          parent_id: null,
          record_state: "ready",
          version: 1,
          direct_child_count: 1,
          is_container: true,
        })),
        roots: ["room", "box"],
      };
    if (path === "/transcription/jobs" || path === "/share-links")
      body = { items: [] };
    if (path === "/nodes/kinds") body = [kind];
    if (path === "/catalogue")
      body = {
        query: null,
        requested_mode: "lexical",
        applied_mode: "lexical",
        semantic_state: "not_requested",
        semantic_model_revision_id: null,
        semantic_detail: null,
        results,
        next_cursor: null,
        has_more: false,
      };
    if (path === `/nodes/${sensorId}/parts`) body = { parts, earlier };
    if (path === `/nodes/${sensorId}/archive`) {
      archived = "2026-12-24T12:00:00Z";
      saved.push([{ op: "archive", reason: url.searchParams.get("reason") }]);
    }
    if (path.startsWith(`/nodes/${sensorId}`) && !path.endsWith("/parts")) {
      if (!path.endsWith("/contents"))
        body = {
          ...sensor,
          part_count: parts.length,
          had_parts: true,
          archived_at: archived,
          left_as: archived ? "given_away" : null,
        };
    }
    if (path === "/catalogue/commands") {
      const { commands } = request.postDataJSON() as { commands: Command[] };
      saved.push(commands);
      for (const { op, node, to, reason } of commands) {
        const gone = parts.find(({ id }) => id === node);
        if (!gone || to === sensorId) continue;
        parts = parts.filter(({ id }) => id !== node);
        earlier.push({
          ...gone,
          left_at: "2026-12-24T11:00:00Z",
          left_as: op === "archive" ? reason : null,
          archived: op === "archive",
          now_in: op === "archive" ? null : gone.kept_before,
        });
      }
      body = {
        operation_id: "operation",
        dry_run: false,
        applied: true,
        results: commands.map((command, index) => ({
          index,
          op: command.op,
          node_id: command.op === "create" ? sensorId : command.node,
          changed: true,
          summary: "",
        })),
        nodes: [],
      };
    }
    await route.fulfill({ json: body });
  });
}

async function check(page: Page, include?: string): Promise<void> {
  const axe = new AxeBuilder({ page });
  const { violations } = await (include ? axe.include(include) : axe).analyze();
  expect(violations).toEqual([]);
  expect(
    await page.evaluate(
      () => window.document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
}

for (const width of [1280, 390]) {
  test(`shows, replaces and takes out parts at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const saved: Command[][] = [];
    await open(page, saved);
    const shot = (name: string, fullPage = false) =>
      page.screenshot({
        path: testInfo.outputPath(`${name}-${width}.png`),
        fullPage,
      });

    await page.goto(`/catalogue/${sensorId}`);
    const card = page.getByRole("region", { name: "Parts", exact: true });
    await expect(card.getByRole("listitem")).toHaveCount(3);
    await check(page);
    await shot("record", true);

    await card.getByRole("button", { name: /Take out DHT22/ }).click();
    await expect(page.getByText(/is back in Electronics 1/)).toBeVisible();
    await expect(card.getByText("1 earlier part")).toBeVisible();
    expect(saved.at(-1)).toMatchObject([
      { op: "move", node: "dht", to: "box", expected_version: 3 },
    ]);

    await card.getByRole("button", { name: /Replace BMP180/ }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("button", { name: /BMP280/ }).click();
    await shot("replace");
    await check(page, "[role=dialog]");
    await dialog.getByRole("button", { name: "Replace", exact: true }).click();
    await expect(dialog).toHaveCount(0);
    expect(saved.at(-1)).toMatchObject([
      { op: "archive", node: "bmp", reason: "worn_out" },
      { op: "move", node: "bmp280", to: sensorId, as_part: true },
    ]);
    await card.getByText("2 earlier parts").click();
    await expect(card.getByText(/worn out/)).toBeVisible();
    await shot("earlier");

    await card.getByRole("button", { name: "Take apart…" }).click();
    await shot("apart");
    await check(page, "[role=dialog]");
    await dialog.getByRole("button", { name: "Cancel" }).click();

    await page.getByRole("button", { name: "Archive record" }).click();
    await dialog.getByLabel("Given away").check();
    await shot("archive");
    await check(page, "[role=dialog]");
    await dialog.getByRole("button", { name: "Archive", exact: true }).click();
    await expect(
      page.getByRole("region", { name: "What happened to it" }),
    ).toHaveText(/Given away, archived on 24 December 2026/);
    expect(saved.at(-1)).toEqual([{ op: "archive", reason: "given_away" }]);
    await shot("archived");
    expect(errors).toEqual([]);
  });

  test(`makes something from what is ticked at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 860 });
    const saved: Command[][] = [];
    await open(page, saved);
    await page.goto("/catalogue");
    await expect(
      page.getByText("Part of Temperature sensor #31, in Living room"),
    ).toBeVisible();
    await page.getByRole("button", { name: "Select", exact: true }).click();
    await page.getByRole("button", { name: "Select all 3" }).click();
    await page.screenshot({ path: testInfo.outputPath(`ticked-${width}.png`) });
    await page.getByRole("button", { name: "Make something…" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("What is it now?").fill("Weather station");
    await dialog.getByLabel("Where is it?").selectOption("room");
    await page.screenshot({ path: testInfo.outputPath(`make-${width}.png`) });
    await check(page, "[role=dialog]");
    await dialog.getByRole("button", { name: "Make it" }).click();
    await page.waitForURL(`**/catalogue/${sensorId}`);
    expect(saved.at(-1)).toMatchObject([
      { op: "create", name: "Weather station", parent: "room" },
      { op: "take", node: "esp32", count: 1, to: "ref:whole", as_part: true },
      { op: "move", node: "bmp280", to: "ref:whole", as_part: true },
      { op: "move", node: "dht22", to: "ref:whole", as_part: true },
    ]);
  });
}
