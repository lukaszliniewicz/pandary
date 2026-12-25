import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

test.setTimeout(60_000);
const colours: Record<string, string> = {
  sensor: "4b7a4f",
  esp32: "38618c",
  dht22: "8c5a38",
  bmp180: "6b5b8c",
  bmp280: "8c3852",
};
const record = (id: string, title: string | null, values: object = {}) => ({
  id,
  title,
  code: null,
  photo_id: id,
  place: "Electronics 1",
  quantity: null,
  ...values,
});
const words =
  "A temp sensor using an ESP32 board, a DHT temperature and humidity sensor and a pressure sensor. Please find where they were, take them out and put the sensor in the living room.";
const ready = {
  id: "request-1",
  state: "ready",
  version: 2,
  created_at: "2026-12-24T09:00:00Z",
  asked_by: "Test owner",
  record: record("sensor", null, { place: null }),
  photo_ids: ["sensor"],
  recording_ids: ["voice"],
  words,
  arriving: false,
  feedback: null,
  plan: {
    summary:
      "Your temperature sensor goes in the living room, made of three boards from Electronics 1.",
    name: "Temperature sensor",
    place: "Living room",
    parts: [
      {
        said: "ESP32 board",
        sure: true,
        count: 1,
        record: record("esp32", "ESP32 development board", { quantity: 8 }),
        others: [],
      },
      {
        said: "DHT sensor",
        sure: true,
        count: 1,
        record: record("dht22", "DHT22", { code: "14" }),
        others: [],
      },
      {
        said: "pressure sensor",
        sure: false,
        count: 1,
        record: record("bmp180", "BMP180 pressure sensor"),
        others: [record("bmp280", "BMP280 pressure sensor")],
      },
    ],
    also: [
      {
        record: record("station", "Old weather station"),
        what: "Archived the record as worn out",
      },
    ],
    prepared_by: "Claude",
    prepared_at: "2026-12-24T09:04:00Z",
  },
  answered_at: null,
  can_undo: false,
};
const waiting = {
  ...ready,
  id: "request-2",
  state: "waiting",
  version: 1,
  plan: null,
  record: record("printer", "Prusa MK4", { photo_id: null }),
  words: "",
  arriving: true,
};

async function open(page: Page, sent: object[]): Promise<void> {
  let items: object[] = [ready, waiting];
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace("/api/v1", "");
    if (path.startsWith("/media/assets/"))
      return route.fulfill({
        contentType: "image/svg+xml",
        body: `<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300"><rect width="100%" height="100%" fill="#${colours[path.split("/")[3] ?? ""] ?? "777777"}"/><rect x="60" y="100" width="180" height="100" rx="12" fill="#ffffff66"/></svg>`,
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
      body = {
        proposals: [],
        affected_record_count: 0,
        pending_count: 0,
        ready_request_count: items.filter((item) => item === ready).length,
        next_cursor: null,
        has_more: false,
      };
    if (path === "/jobs") body = { jobs: [] };
    if (path === "/locations/tree") body = { nodes: [], roots: [] };
    if (path === "/requests") body = { items };
    if (path === "/requests/request-1/do") {
      sent.push(request.postDataJSON() as object);
      const done = { ...ready, state: "done", version: 3, can_undo: true };
      items = [waiting];
      body = {
        ...done,
        record: record("sensor", "Temperature sensor", {
          place: "Living room",
        }),
      };
    }
    if (path === "/requests/request-1/undo") {
      sent.push(request.postDataJSON() as object);
      items = [ready, waiting];
      body = ready;
    }
    await route.fulfill({ json: body });
  });
}

for (const { width, colorScheme } of [
  { width: 1280, colorScheme: "light" },
  { width: 390, colorScheme: "dark" },
] as const) {
  test(`answers a request in Review at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    await page.emulateMedia({ colorScheme });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const sent: object[] = [];
    await open(page, sent);
    const shot = (name: string) =>
      page.screenshot({ path: testInfo.outputPath(`${name}-${width}.png`) });
    const check = async (): Promise<void> => {
      const { violations } = await new AxeBuilder({ page }).analyze();
      expect(violations).toEqual([]);
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= window.innerWidth,
        ),
      ).toBe(true);
    };

    await page.goto("/review");
    const card = page.getByRole("article");
    await expect(card.getByText("Is this the pressure sensor?")).toBeVisible();
    // One question for three parts. The others are only shown.
    await expect(card.getByRole("link", { name: "DHT22, #14" })).toBeVisible();
    await expect(card.getByText("1 of 8, from Electronics 1")).toBeVisible();
    await expect(page.getByText("Nothing needs your attention")).toBeHidden();
    await expect(
      card.getByText("Archived the record as worn out"),
    ).toBeVisible();
    await check();
    await shot("ready");
    await page.getByText("1 request waits for your assistant").click();
    await check();
    await shot("waiting");

    await card.getByRole("button", { name: "Not like this" }).click();
    await expect(card.getByLabel("What should be different?")).toBeFocused();
    await shot("not-like-this");
    await card.getByRole("button", { name: "Cancel" }).click();
    await expect(
      card.getByRole("button", { name: "Not like this" }),
    ).toBeFocused();

    await card.getByRole("button", { name: /Another one/ }).click();
    await expect(
      card.getByRole("link", { name: "BMP280 pressure sensor" }),
    ).toBeVisible();
    await card.getByRole("button", { name: "Do it" }).click();
    await expect(page.getByText("“Temperature sensor” is done.")).toBeVisible();
    await expect(page.getByRole("article")).toHaveCount(0);
    await shot("done");
    await page.getByRole("button", { name: "Undo" }).click();
    await expect(page.getByRole("article")).toHaveCount(1);
    expect(sent).toEqual([
      { expected_version: 2, picks: { 2: "bmp280" } },
      { expected_version: 3 },
    ]);

    await page.goto("/capture");
    await page.getByRole("checkbox", { name: /This is a request/ }).check();
    await expect(
      page.getByRole("button", { name: "Save request" }),
    ).toBeVisible();
    await check();
    await shot("capture");
    expect(errors).toEqual([]);
  });
}
