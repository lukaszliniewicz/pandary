import AxeBuilder from "@axe-core/playwright";
import { chromium, expect, test, type Page } from "@playwright/test";
import { writeFile } from "node:fs/promises";
import { renderSVG } from "uqr";

const LABEL = "P1:01H8XGJWBWBAQ4ZZZZZZZZZZZZ";
const ISBN = "9780141036144";
const account = "019fc000-0000-7000-8000-000000000010";
const workspace = "019fc000-0000-7000-8000-000000000011";
const box = "019fc000-0000-7000-8000-000000000020";

/** The bars of an EAN-13 barcode, as an SVG picture. */
function ean13(digits: string): string {
  const left =
    "0001101 0011001 0010011 0111101 0100011 0110001 0101111 0111011 0110111 0001011".split(
      " ",
    );
  const parity =
    "LLLLLL LLGLGG LLGGLG LLGGGL LGLLGG LGGLLG LGGGLL LGLGLG LGLGGL LGGLGL".split(
      " ",
    );
  const invert = (bits: string) =>
    [...bits].map((bit) => (bit === "0" ? "1" : "0")).join("");
  const right = left.map(invert);
  const middle = right.map((bits) => [...bits].reverse().join(""));
  const code = [...digits].map(Number);
  const pattern = parity[code[0]!]!;
  const bars =
    "101" +
    code
      .slice(1, 7)
      .map((digit, index) => (pattern[index] === "L" ? left : middle)[digit])
      .join("") +
    "01010" +
    code
      .slice(7)
      .map((digit) => right[digit])
      .join("") +
    "101";
  const lines = [...bars]
    .map((bit, index) =>
      bit === "1"
        ? `<rect x="${20 + index * 4}" y="20" width="4" height="150"/>`
        : "",
    )
    .join("");
  return `<svg xmlns="http://www.w3.org/2000/svg" width="420" height="190"><rect width="420" height="190" fill="white"/>${lines}</svg>`;
}

/** A QR code with a size of its own, which uqr leaves to the page. */
const qrCode = (text: string) =>
  renderSVG(text, { ecc: "M" }).replace(
    "<svg ",
    '<svg width="260" height="260" ',
  );

/** A photo-like picture of a code on a plain background. */
async function photo(page: Page, svg: string, type: "png" | "jpeg") {
  const studio = await page.context().newPage();
  await studio.setViewportSize({ width: 640, height: 480 });
  await studio.setContent(
    `<body style="margin:0;display:grid;place-items:center;height:100vh;background:#b9a98f"><div style="transform:rotate(4deg);background:white;padding:16px">${svg}</div></body>`,
  );
  const picture = await studio.screenshot({ type });
  await studio.close();
  return picture;
}

async function serve(page: Page): Promise<URLSearchParams[]> {
  const searches: URLSearchParams[] = [];
  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api/v1", "");
    let status = 200;
    let body: unknown = [];
    if (path === "/auth/me")
      body = {
        account_id: account,
        workspace_id: workspace,
        session_id: "019fc000-0000-7000-8000-000000000012",
        device_id: null,
        role: "owner",
        client_kind: "web",
        expires_at: "2027-10-01T00:00:00Z",
        account: {
          id: account,
          email: "owner@example.test",
          display_name: "Test owner",
          must_change_password: false,
        },
        workspace: { id: workspace, name: "Workshop", slug: "workshop" },
      };
    if (path === "/health") body = { status: "ok" };
    if (path === "/locations/tree") body = { nodes: [] };
    if (path === "/catalogue/views") body = { views: [] };
    if (path === "/catalogue") {
      searches.push(url.searchParams);
      body = {
        results: [],
        has_more: false,
        applied_mode: "lexical",
        semantic_state: "not_requested",
        semantic_detail: null,
      };
    }
    if (path === `/labels/${encodeURIComponent(LABEL)}`)
      body = { node_id: box };
    if (path === `/nodes/${box}`) {
      status = 404;
      body = { detail: "Node not found" };
    }
    await route.fulfill({ status, json: body });
  });
  return searches;
}

for (const width of [1280, 390]) {
  test(`reads a photo of a barcode and of a label at ${width}px`, async ({
    page,
  }, testInfo) => {
    const outside: string[] = [];
    page.on("request", (request) => {
      if (
        !/^(blob|data):/.test(request.url()) &&
        new URL(request.url()).hostname !== "127.0.0.1"
      )
        outside.push(request.url());
    });
    await page.setViewportSize({ width, height: 860 });
    const searches = await serve(page);
    // Playwright's own Chrome has no camera here, as on a desk without one.
    await page.goto("/catalogue");
    await page.getByRole("button", { name: "Scan", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Scan a label or book" });
    await expect(dialog).toContainText(
      "Take or choose a photo of the code instead.",
    );
    await page.screenshot({ path: testInfo.outputPath(`scan-${width}.png`) });
    const { violations } = await new AxeBuilder({ page })
      .include(".scan-dialog")
      .analyze();
    expect(violations).toEqual([]);

    const input = dialog.getByLabel("Photo of a label or barcode");
    await input.setInputFiles({
      name: "book.jpg",
      mimeType: "image/jpeg",
      buffer: await photo(page, ean13(ISBN), "jpeg"),
    });
    await expect(dialog).toHaveCount(0);
    await expect(page.getByLabel("Search catalogue")).toHaveValue(ISBN);
    await expect(page.getByText("This book is not here yet")).toBeVisible();
    expect(searches.at(-1)?.get("q")).toBe(ISBN);
    await page.screenshot({ path: testInfo.outputPath(`book-${width}.png`) });
    await page.getByRole("link", { name: "Add this book" }).click();
    await expect(page.getByLabel(/ISBN or barcode/)).toHaveValue(ISBN);
    await page.screenshot({
      path: testInfo.outputPath(`capture-${width}.png`),
      fullPage: true,
    });

    await page.goto("/catalogue");
    await page.getByRole("button", { name: "Scan", exact: true }).click();
    await input.setInputFiles({
      name: "label.png",
      mimeType: "image/png",
      buffer: await photo(page, qrCode(LABEL), "png"),
    });
    await page.waitForURL(`**/catalogue/${box}`);
    expect(outside).toEqual([]);
  });
}

test("reads a label from the live camera", async ({
  page,
  baseURL,
}, testInfo) => {
  // Chrome plays a file of JPEG frames as its camera.
  const frame = await photo(page, qrCode(LABEL), "jpeg");
  const film = testInfo.outputPath("camera.mjpeg");
  await writeFile(film, Buffer.concat(Array.from({ length: 30 }, () => frame)));
  const browser = await chromium.launch({
    channel: process.env.CI ? undefined : "chrome",
    args: [
      "--use-fake-ui-for-media-stream",
      "--use-fake-device-for-media-stream",
      `--use-file-for-fake-video-capture=${film}`,
    ],
  });
  try {
    const live = await browser.newPage({ baseURL });
    await serve(live);
    await live.goto("/catalogue");
    await live.getByRole("button", { name: "Scan", exact: true }).click();
    await live.waitForURL(`**/catalogue/${box}`);
  } finally {
    await browser.close();
  }
});
