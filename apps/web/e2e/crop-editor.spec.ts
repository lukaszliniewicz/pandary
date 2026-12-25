import { expect, test, type Page, type Route } from "@playwright/test";

const nodeId = "019fc000-0000-7000-8000-000000000101";
const proposalId = "019fc000-0000-7000-8000-000000000102";
const portraitMediaId = "019fc000-0000-7000-8000-000000000103";
const unrelatedMediaId = "019fc000-0000-7000-8000-000000000104";
const workspaceId = "019fc000-0000-7000-8000-000000000105";

type JsonObject = Record<string, unknown>;

const kind = {
  id: "019fc000-0000-7000-8000-000000000106",
  key: "item",
  display_name: "Item",
  icon: null,
  suggests_children: false,
  label_by_default: false,
  usually_portable: true,
  is_structural: false,
};

const session = {
  account_id: "019fc000-0000-7000-8000-000000000107",
  workspace_id: workspaceId,
  session_id: "019fc000-0000-7000-8000-000000000108",
  device_id: null,
  role: "owner",
  client_kind: "web",
  expires_at: "2026-09-08T08:00:00Z",
  account: {
    id: "019fc000-0000-7000-8000-000000000107",
    email: "owner@example.test",
    display_name: "Pandary owner",
    must_change_password: false,
  },
  workspace: {
    id: workspaceId,
    name: "Workshop",
    slug: "workshop",
  },
};

const nodeDetail = {
  id: nodeId,
  parent_id: null,
  kind,
  provisional_name: "Tall desk drawer",
  description: null,
  record_state: "needs_review",
  version: 7,
  properties: {},
  representative_media_id: portraitMediaId,
  representative_media_source: "automatic",
  breadcrumb: [],
  direct_child_count: 0,
  observations: [
    {
      id: "019fc000-0000-7000-8000-000000000109",
      kind: "photo",
      raw_user_text: null,
      barcode_value: null,
      captured_at: "2026-08-14T10:00:00Z",
      received_at: "2026-08-14T10:00:00Z",
      media: [
        {
          id: portraitMediaId,
          mime_type: "image/jpeg",
          byte_size: 1024,
          width: 300,
          height: 900,
          role: "original",
          position: 0,
          url: `/api/v1/media/assets/${portraitMediaId}`,
        },
        {
          id: unrelatedMediaId,
          mime_type: "image/jpeg",
          byte_size: 1024,
          width: 900,
          height: 300,
          role: "original",
          position: 1,
          url: `/api/v1/media/assets/${unrelatedMediaId}`,
        },
      ],
    },
  ],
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
  created_at: "2026-08-14T10:00:00Z",
  updated_at: "2026-08-14T10:00:00Z",
  archived_at: null,
};

const reviewInbox = {
  affected_record_count: 1,
  proposals: [
    {
      id: proposalId,
      node_id: nodeId,
      node_title: "Tall desk drawer",
      node_kind: "item",
      representative_media_id: portraitMediaId,
      subject_type: "decomposition",
      field_key: "decomposition",
      value: [
        {
          title: "Tall ruler",
          description: "A ruler in the left compartment.",
          kind_key: "item",
          quantity: 1,
          media_asset_ids: [portraitMediaId],
          crop: {
            source_media_id: portraitMediaId,
            coordinate_space: "normalized_orientation_v1",
            rect: {
              x: "0.125",
              y: "0.25",
              width: "0.5",
              height: "0.625",
            },
          },
        },
        {
          title: "Wide label",
          description: "A separate label photograph.",
          kind_key: "item",
          quantity: 1,
          media_asset_ids: [unrelatedMediaId],
        },
      ],
      value_type: "json",
      value_schema: {},
      previous_value: null,
      source_kind: "model",
      confidence: 0.9,
      evidence_note: null,
      evidence_media: [
        { id: portraitMediaId, mime_type: "image/jpeg" },
        { id: unrelatedMediaId, mime_type: "image/jpeg" },
      ],
      created_at: "2026-08-14T10:01:00Z",
    },
  ],
};

function portraitSvg(): string {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="300" height="900" viewBox="0 0 300 900"><rect width="300" height="900" fill="#5a3e89"/><rect x="32" y="86" width="236" height="730" rx="16" fill="#e4d6ff"/><path d="M70 160h160v580H70z" fill="#8b6cbd"/><circle cx="150" cy="450" r="82" fill="#f5c451"/></svg>`;
}

function unrelatedSvg(): string {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="900" height="300" viewBox="0 0 900 300"><rect width="900" height="300" fill="#426d8a"/><rect x="70" y="65" width="760" height="170" rx="18" fill="#d6efff"/></svg>`;
}

async function json(route: Route, body: unknown, status = 200): Promise<void> {
  await route.fulfill({
    status,
    contentType: "application/json",
    body: JSON.stringify(body),
  });
}

async function optionValues(
  select: import("@playwright/test").Locator,
): Promise<string[]> {
  return select
    .locator("option")
    .evaluateAll((options) =>
      options.map((option) => (option as HTMLOptionElement).value),
    );
}

async function mockPandaryApi(page: Page): Promise<{
  splitRequest: () => JsonObject | null;
}> {
  let capturedSplitRequest: JsonObject | null = null;

  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const method = request.method();

    if (path === "/api/v1/auth/me") return json(route, session);
    if (path === "/api/v1/health") return json(route, { status: "ok" });
    if (path === "/api/v1/identity/workspaces") {
      return json(route, [
        {
          ...session.workspace,
          role: "owner",
          membership_id: "019fc000-0000-7000-8000-000000000110",
          membership_version: 1,
          current: true,
        },
      ]);
    }
    if (path === "/api/v1/review") return json(route, reviewInbox);
    if (path === "/api/v1/nodes/kinds") return json(route, [kind]);
    if (path === `/api/v1/nodes/${nodeId}` && method === "GET") {
      return json(route, nodeDetail);
    }
    if (path === `/api/v1/nodes/${nodeId}/split` && method === "POST") {
      capturedSplitRequest = request.postDataJSON() as JsonObject;
      return json(route, {
        event_id: "019fc000-0000-7000-8000-000000000111",
        operation_id: capturedSplitRequest.operation_id,
        event_type: "split",
        source_node_ids: [nodeId],
        result_node_ids: [
          "019fc000-0000-7000-8000-000000000112",
          "019fc000-0000-7000-8000-000000000113",
        ],
        target_node_id: null,
      });
    }
    if (path === `/api/v1/media/assets/${portraitMediaId}`) {
      return route.fulfill({
        status: 200,
        contentType: "image/svg+xml",
        body: portraitSvg(),
      });
    }
    if (path === `/api/v1/media/assets/${unrelatedMediaId}`) {
      return route.fulfill({
        status: 200,
        contentType: "image/svg+xml",
        body: unrelatedSvg(),
      });
    }
    return json(route, { detail: `Unmocked ${method} ${path}` }, 501);
  });

  return { splitRequest: () => capturedSplitRequest };
}

async function expectBoundedPhotoChoices(
  editor: ReturnType<Page["locator"]>,
): Promise<void> {
  const choices = editor.getByRole("button", { name: /Use original photo/ });
  for (const choice of await choices.all()) {
    const image = choice.locator("img");
    await expect
      .poll(() =>
        image.evaluate(
          (node: HTMLImageElement) => node.complete && node.naturalWidth > 0,
        ),
      )
      .toBe(true);
    const box = await choice.boundingBox();
    expect(box?.width).toBeLessThanOrEqual(70);
    expect(box?.height).toBeLessThanOrEqual(60);
  }
}

test("Review seeds canonical model crops, constrains proposal evidence, and keeps a tall crop editor usable", async ({
  page,
}, testInfo) => {
  const requests = await mockPandaryApi(page);
  await page.setViewportSize({ width: 390, height: 780 });
  await page.goto("/review");

  const record = page
    .locator("article.record-group")
    .filter({ hasText: "Tall desk drawer" });
  await expect(record).toBeVisible();
  await record.getByRole("button", { name: "Review split" }).click();

  const proposalEditor = page.locator("section.split-editor");
  await expect(
    proposalEditor.getByRole("heading", { name: "Review suggested items" }),
  ).toBeVisible();

  const proposalSources = proposalEditor.getByLabel("Crop source photo");
  await expect(proposalSources).toHaveCount(2);
  await expect(proposalSources.nth(0)).toHaveValue(portraitMediaId);
  expect(await optionValues(proposalSources.nth(0))).toEqual([
    "",
    portraitMediaId,
  ]);
  expect(await optionValues(proposalSources.nth(1))).toEqual([
    "",
    unrelatedMediaId,
  ]);

  await expect(
    proposalEditor.getByLabel("Left edge crop percentage value").nth(0),
  ).toHaveValue("12.5");
  await expect(
    proposalEditor.getByLabel("Top edge crop percentage value").nth(0),
  ).toHaveValue("25.0");
  await expect(
    proposalEditor.getByLabel("Width crop percentage value").nth(0),
  ).toHaveValue("50.0");
  await expect(
    proposalEditor.getByLabel("Height crop percentage value").nth(0),
  ).toHaveValue("62.5");
  await expect(
    proposalEditor.locator(".crop-rectangle").first(),
  ).toHaveAttribute(
    "style",
    /left: 12\.5%; top: 25%; width: 50%; height: 62\.5%/,
  );

  await expectBoundedPhotoChoices(proposalEditor);
  await proposalEditor.screenshot({
    path: testInfo.outputPath("split-proposal.png"),
  });

  await proposalEditor.getByRole("button", { name: "Cancel" }).click();
  await expect(proposalEditor).toHaveCount(0);

  await record.getByRole("button", { name: "Split into items" }).click();
  const manualEditor = page.locator("section.split-editor");
  await expect(
    manualEditor.getByRole("heading", { name: "Create separate item records" }),
  ).toBeVisible();

  const manualSource = manualEditor.getByLabel("Crop source photo").nth(0);
  expect(await optionValues(manualSource)).toEqual([
    "",
    portraitMediaId,
    unrelatedMediaId,
  ]);
  await manualSource.selectOption(portraitMediaId);
  const cropOriginal = manualEditor.getByRole("button", {
    name: "Crop this original",
  });
  await expect(cropOriginal).toBeEnabled();
  await cropOriginal.click();

  const surface = manualEditor.getByRole("group", {
    name: "Pointer crop surface for result 1",
  });
  await expect(surface).toBeVisible();
  const original = surface.getByAltText("Original evidence used for this crop");
  await expect(original).toBeVisible();

  const naturalSize = await original.evaluate((image) => ({
    width: (image as HTMLImageElement).naturalWidth,
    height: (image as HTMLImageElement).naturalHeight,
  }));
  expect(naturalSize).toEqual({ width: 300, height: 900 });
  const surfaceBox = await surface.boundingBox();
  const paintedContent = surface.locator(".crop-painted-clip");
  const paintedBox = await paintedContent.boundingBox();
  if (!surfaceBox || !paintedBox) {
    throw new Error("The crop surface did not expose painted image bounds.");
  }
  expect(paintedBox.x).toBeGreaterThanOrEqual(surfaceBox.x - 1);
  expect(paintedBox.y).toBeGreaterThanOrEqual(surfaceBox.y - 1);
  expect(paintedBox.x + paintedBox.width).toBeLessThanOrEqual(
    surfaceBox.x + surfaceBox.width + 1,
  );
  expect(paintedBox.y + paintedBox.height).toBeLessThanOrEqual(
    surfaceBox.y + surfaceBox.height + 1,
  );
  expect(paintedBox.height / paintedBox.width).toBeCloseTo(3, 1);

  const leftNumber = manualEditor
    .getByRole("spinbutton", {
      name: "Left edge crop percentage value",
    })
    .nth(0);
  const widthRange = manualEditor
    .getByRole("slider", {
      name: "Width crop percentage",
    })
    .nth(0);
  const widthNumber = manualEditor
    .getByRole("spinbutton", {
      name: "Width crop percentage value",
    })
    .nth(0);
  await expect(widthRange).toBeVisible();
  await expect(widthNumber).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);

  const eastHandle = manualEditor
    .getByRole("button", {
      name: "Resize crop from the right edge",
    })
    .nth(0);
  await eastHandle.scrollIntoViewIfNeeded();
  const resizedPaintedBox = await paintedContent.boundingBox();
  if (!resizedPaintedBox) {
    throw new Error("The painted image bounds moved out of layout.");
  }
  const handlePoint = {
    x: resizedPaintedBox.x + resizedPaintedBox.width - 5,
    y: resizedPaintedBox.y + resizedPaintedBox.height / 2,
  };
  await expect
    .poll(() =>
      page.evaluate(
        ({ x, y }) =>
          document.elementFromPoint(x, y)?.getAttribute("aria-label"),
        handlePoint,
      ),
    )
    .toBe("Resize crop from the right edge");

  await page.mouse.move(handlePoint.x, handlePoint.y);
  await page.mouse.down();
  await page.mouse.move(
    resizedPaintedBox.x + resizedPaintedBox.width / 2,
    handlePoint.y,
  );
  await page.mouse.up();
  await expect
    .poll(async () => Number(await widthNumber.inputValue()))
    .toBeGreaterThan(40);
  await expect
    .poll(async () => Number(await widthNumber.inputValue()))
    .toBeLessThan(60);

  const cropRectangle = manualEditor.locator(".crop-rectangle").nth(0);
  const rectangleBox = await cropRectangle.boundingBox();
  if (!rectangleBox)
    throw new Error("The crop rectangle did not have a layout box.");
  const leftBeforeSecondPointer = await leftNumber.inputValue();
  const moveStart = {
    x: rectangleBox.x + rectangleBox.width / 2,
    y: rectangleBox.y + rectangleBox.height / 2,
  };
  await page.mouse.move(moveStart.x, moveStart.y);
  await page.mouse.down();
  await surface.evaluate((element) => {
    element.dispatchEvent(
      new PointerEvent("pointermove", {
        bubbles: true,
        pointerId: 2,
        clientX: 0,
        clientY: 0,
      }),
    );
    element.dispatchEvent(
      new PointerEvent("pointerup", { bubbles: true, pointerId: 2 }),
    );
  });
  expect(await leftNumber.inputValue()).toBe(leftBeforeSecondPointer);
  await page.mouse.move(
    resizedPaintedBox.x + resizedPaintedBox.width - 2,
    moveStart.y,
  );
  await page.mouse.up();
  await expect
    .poll(async () => Number(await leftNumber.inputValue()))
    .toBeGreaterThan(20);

  const widthBeforeKeyboard = Number(await widthNumber.inputValue());
  await widthRange.focus();
  await widthRange.press("ArrowLeft");
  await expect
    .poll(async () => Number(await widthNumber.inputValue()))
    // The editor's canonical crop invariant clamps either dimension at 2%.
    .toBeCloseTo(Math.max(2, widthBeforeKeyboard - 0.1), 1);
  const heightRange = manualEditor
    .getByRole("slider", {
      name: "Height crop percentage",
    })
    .nth(0);
  const heightNumber = manualEditor
    .getByRole("spinbutton", {
      name: "Height crop percentage value",
    })
    .nth(0);
  const heightBeforeKeyboard = Number(await heightNumber.inputValue());
  await heightNumber.focus();
  await heightNumber.press("ArrowDown");
  await expect
    .poll(async () => Number(await heightRange.inputValue()))
    // The editor's canonical crop invariant clamps either dimension at 2%.
    .toBeCloseTo(Math.max(2, heightBeforeKeyboard - 0.1), 1);

  // Reset only after the keyboard assertions: this verifies the initially
  // full-bleed corner is directly touchable without affecting the gesture
  // calculations above.
  await leftNumber.fill("0");
  await manualEditor
    .getByRole("spinbutton", { name: "Top edge crop percentage value" })
    .nth(0)
    .fill("0");
  await widthNumber.fill("100");
  await heightNumber.fill("100");
  const northwestHandle = manualEditor
    .getByRole("button", { name: "Resize crop from the top left edge" })
    .nth(0);
  await expect(northwestHandle).toBeVisible();
  await northwestHandle.scrollIntoViewIfNeeded();
  const refreshedPaintedBox = await paintedContent.boundingBox();
  const cornerBox = await northwestHandle.boundingBox();
  if (!cornerBox || !refreshedPaintedBox) {
    throw new Error("The initial crop corner did not expose a touch target.");
  }
  expect(cornerBox.x).toBeLessThanOrEqual(refreshedPaintedBox.x + 1);
  expect(cornerBox.y).toBeLessThanOrEqual(refreshedPaintedBox.y + 1);
  const cornerPoint = { x: cornerBox.x + 8, y: cornerBox.y + 8 };
  await expect
    .poll(() =>
      page.evaluate(
        ({ x, y }) =>
          document.elementFromPoint(x, y)?.getAttribute("aria-label"),
        cornerPoint,
      ),
    )
    .toBe("Resize crop from the top left edge");
  // The component seam below dispatches the matching drag and proves the
  // normalized crop update. Here we verify the narrow physical viewport can
  // reach the untouched full-bleed target directly.
  await northwestHandle.click({ position: { x: 8, y: 8 } });

  await expectBoundedPhotoChoices(manualEditor);
  await manualEditor.screenshot({
    path: testInfo.outputPath("split-manual-crop.png"),
  });

  await manualEditor.getByRole("button", { name: "Confirm 2 results" }).click();
  await expect.poll(() => requests.splitRequest()).not.toBeNull();
  const submittedPart = (requests.splitRequest()?.parts as JsonObject[])[0];
  expect(submittedPart).toMatchObject({
    representative_media_id: null,
    crop: {
      source_media_id: portraitMediaId,
      coordinate_space: "normalized_orientation_v1",
      rect: expect.objectContaining({
        x: expect.any(Number),
        y: expect.any(Number),
        width: expect.any(Number),
        height: expect.any(Number),
      }),
    },
  });
});
