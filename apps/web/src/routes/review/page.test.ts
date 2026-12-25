// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { tick } from "svelte";

import type {
  AttributeDefinition,
  DeferredReviewCapture,
  FocusReviewDecompositionProposal,
  FocusReviewSlide,
  LocationTree,
  NodeDetail,
  NodeKind,
  NodeReclassificationView,
  ReviewProposal,
} from "$lib/api/types";

import ReviewPage from "./+page.svelte";

const {
  apiMock,
  notifyMock,
  replaceStateMock,
  newUuidMock,
  ApiErrorMock,
  pathsMock,
  gotoMock,
  afterNavigateCallbacks,
} = vi.hoisted(() => {
  class ApiErrorMock extends Error {
    constructor(
      message: string,
      readonly status: number,
      readonly detail: unknown,
    ) {
      super(message);
    }
  }
  return {
    pathsMock: { base: "" },
    apiMock: vi.fn(),
    notifyMock: vi.fn(),
    replaceStateMock: vi.fn((url: string | URL) => {
      window.history.replaceState({}, "", url);
    }),
    newUuidMock: vi.fn(() => "test-operation"),
    gotoMock: vi.fn(async () => undefined),
    afterNavigateCallbacks: [] as Array<(navigation: unknown) => void>,
    ApiErrorMock,
  };
});

/**
 * A same-page navigation, as the router reports it to afterNavigate. After a
 * shallow replaceState the router's URL can be stale (`reported`), so the page
 * must read the browser's address instead.
 */
async function navigateWithinReview(
  path: string,
  reported = path,
): Promise<void> {
  window.history.pushState({}, "", path);
  const url = new URL(reported, window.location.origin);
  for (const callback of afterNavigateCallbacks)
    callback({
      from: { route: { id: "/review" } },
      to: { route: { id: "/review" }, url },
      type: "link",
    });
  await tick();
}

vi.mock("$app/navigation", () => ({
  afterNavigate: (callback: (navigation: unknown) => void) =>
    afterNavigateCallbacks.push(callback),
  goto: gotoMock,
  replaceState: replaceStateMock,
}));
vi.mock("$app/paths", () => ({
  resolve: (path: string, params?: Record<string, string>) =>
    pathsMock.base +
    path.replace(/\[([^\]]+)\]/g, (match, key: string) =>
      params?.[key] === undefined ? match : encodeURIComponent(params[key]),
    ),
}));
// Scenarios that only script the suggestions get the server's page fields filled in.
vi.mock("$lib/api/client", () => ({
  api: async (...args: [path: string, options?: unknown]) => {
    const [path] = args;
    // Requests have tests of their own.
    if (path === "/requests") return { items: [] };
    const result: unknown = await apiMock(...args);
    if (
      path.startsWith("/review?limit=") &&
      result !== null &&
      typeof result === "object" &&
      "proposals" in result &&
      Array.isArray(result.proposals)
    )
      return {
        pending_count: result.proposals.length,
        affected_record_count: new Set(
          result.proposals.map((row: { node_id: string }) => row.node_id),
        ).size,
        next_cursor: null,
        has_more: false,
        ...result,
      };
    if (
      path.startsWith("/reclassifications?") &&
      result !== null &&
      typeof result === "object" &&
      "reclassifications" in result &&
      Array.isArray(result.reclassifications)
    )
      return {
        total: result.reclassifications.length,
        next_cursor: null,
        has_more: false,
        ...result,
      };
    return result;
  },
  ApiError: ApiErrorMock,
  mediaUrl: (mediaId: string, variant = "original") =>
    variant === "original"
      ? `/media/${mediaId}`
      : `/media/${mediaId}?variant=${variant}`,
}));
vi.mock("$lib/browserCrypto", () => ({
  newUuid: newUuidMock,
  sha256Hex: async () => "a".repeat(64),
}));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));

let reviewProposals: ReviewProposal[];
let deferredCaptures: DeferredReviewCapture[];
let focusSlides: FocusReviewSlide[];
let reclassifications: NodeReclassificationView[];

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

function focusSlide(
  id: string,
  overrides: Partial<FocusReviewSlide> = {},
): FocusReviewSlide {
  return {
    slide_id: `node-${id}:observation-${id}`,
    node_id: `node-${id}`,
    observation_id: `observation-${id}`,
    fifo_at: "2026-08-12T10:00:00Z",
    observed_at: "2026-08-12T10:00:00Z",
    received_at: "2026-08-12T10:00:01Z",
    node_version: 1,
    node_state: "captured",
    node_kind: "item",
    node_title: `Unclassified photo ${id}`,
    node_description: "A bounded current description",
    node_description_truncated: false,
    node_properties: { colour: "purple" },
    node_properties_truncated: false,
    parent_id: null,
    representative_media_id: `media-${id}`,
    raw_user_text: "The original captured note",
    raw_user_text_truncated: false,
    barcode_value: null,
    media: [
      {
        media_asset_id: `media-${id}`,
        mime_type: "image/jpeg",
        byte_size: 1234,
        width: 4000,
        height: 3000,
        role: "original",
        position: 0,
        content_url: `/api/v1/media/assets/media-${id}`,
      },
    ],
    available_media_count: 1,
    available_media_truncated: false,
    processing_run: null,
    decomposition_proposal: null,
    manual_split_allowed: false,
    ...overrides,
  };
}

function nodeDetail(
  id: string,
  overrides: Partial<NodeDetail> = {},
): NodeDetail {
  return {
    id: `node-${id}`,
    parent_id: null,
    kind: {
      id: "kind-item",
      key: "item",
      display_name: "Item",
      icon: null,
      suggests_children: false,
      label_by_default: false,
      usually_portable: true,
      is_structural: false,
    },
    provisional_name: `Unclassified photo ${id}`,
    description: "A bounded current description",
    record_state: "captured",
    version: 1,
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
    created_at: "2026-08-12T10:00:00Z",
    updated_at: "2026-08-12T10:00:00Z",
    archived_at: null,
    ...overrides,
  };
}

function locationTree(): LocationTree {
  return {
    roots: ["place-home"],
    nodes: [
      {
        id: "place-home",
        parent_id: null,
        name: "Home",
        kind: {
          id: "kind-place",
          key: "place",
          display_name: "Place",
          icon: null,
          suggests_children: true,
          label_by_default: false,
          usually_portable: false,
          is_structural: true,
        },
        record_state: "ready",
        version: 1,
        direct_child_count: 0,
      },
    ],
  };
}

function attributeDefinition(
  key: string,
  overrides: Partial<AttributeDefinition> = {},
): AttributeDefinition {
  return {
    id: `definition-${key}`,
    key,
    revision: 1,
    display_name: key.replace(
      /(^|_)([a-z])/g,
      (_, prefix, letter) => `${prefix ? " " : ""}${letter.toUpperCase()}`,
    ),
    value_type: "text",
    value_schema: {},
    facetable: true,
    searchable: true,
    display_priority: 0,
    search_weight: 1,
    applicable_kind_keys: ["item"],
    is_system: false,
    retired_at: null,
    mutation_pin_supported: true,
    ...overrides,
  };
}

class FocusVoiceTrack {
  stop = vi.fn();
}

class FocusVoiceMediaRecorder {
  static instances: FocusVoiceMediaRecorder[] = [];
  static isTypeSupported = vi.fn(
    (mimeType: string) => mimeType === "audio/webm;codecs=opus",
  );
  state: RecordingState = "inactive";
  mimeType: string;
  ondataavailable: ((event: BlobEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  onstop: ((event: Event) => void) | null = null;
  timeslice: number | undefined;

  constructor(
    readonly stream: MediaStream,
    options?: MediaRecorderOptions,
  ) {
    this.mimeType = options?.mimeType ?? "audio/webm";
    FocusVoiceMediaRecorder.instances.push(this);
  }

  start(timeslice?: number): void {
    this.state = "recording";
    this.timeslice = timeslice;
  }

  stop(): void {
    if (this.state === "inactive") return;
    this.state = "inactive";
    this.ondataavailable?.({
      data: new Blob(["final voice note"], { type: "audio/webm;codecs=opus" }),
    } as BlobEvent);
    this.onstop?.({} as Event);
  }

  emitError(error: Error): void {
    this.onerror?.(new ErrorEvent("error", { error }));
  }
}

function installFocusVoiceMocks(): {
  getUserMedia: ReturnType<typeof vi.fn>;
  track: FocusVoiceTrack;
  revokeObjectUrl: ReturnType<typeof vi.fn>;
  restore: () => void;
} {
  const mediaDevices = Object.getOwnPropertyDescriptor(
    navigator,
    "mediaDevices",
  );
  const mediaRecorder = Object.getOwnPropertyDescriptor(
    globalThis,
    "MediaRecorder",
  );
  const createObjectUrl = Object.getOwnPropertyDescriptor(
    URL,
    "createObjectURL",
  );
  const revokeObjectUrlDescriptor = Object.getOwnPropertyDescriptor(
    URL,
    "revokeObjectURL",
  );
  const track = new FocusVoiceTrack();
  const getUserMedia = vi.fn().mockResolvedValue({
    getTracks: () => [track],
  } as unknown as MediaStream);
  const revokeObjectUrl = vi.fn();
  let objectUrl = 0;
  FocusVoiceMediaRecorder.instances = [];
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia },
  });
  Object.defineProperty(globalThis, "MediaRecorder", {
    configurable: true,
    value: FocusVoiceMediaRecorder,
  });
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    value: vi.fn(() => `blob:focus-voice-${++objectUrl}`),
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    value: revokeObjectUrl,
  });
  return {
    getUserMedia,
    track,
    revokeObjectUrl,
    restore: () => {
      if (mediaDevices)
        Object.defineProperty(navigator, "mediaDevices", mediaDevices);
      else delete (navigator as { mediaDevices?: MediaDevices }).mediaDevices;
      if (mediaRecorder)
        Object.defineProperty(globalThis, "MediaRecorder", mediaRecorder);
      else
        delete (globalThis as { MediaRecorder?: typeof MediaRecorder })
          .MediaRecorder;
      if (createObjectUrl)
        Object.defineProperty(URL, "createObjectURL", createObjectUrl);
      else
        delete (URL as { createObjectURL?: typeof URL.createObjectURL })
          .createObjectURL;
      if (revokeObjectUrlDescriptor)
        Object.defineProperty(
          URL,
          "revokeObjectURL",
          revokeObjectUrlDescriptor,
        );
      else
        delete (URL as { revokeObjectURL?: typeof URL.revokeObjectURL })
          .revokeObjectURL;
    },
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

function selectionButton(fieldKey: string): HTMLElement {
  return screen.getByRole("button", {
    name: new RegExp(`(?:Select|Deselect) ${fieldKey}`),
  });
}

async function pointerSelect(
  button: HTMLElement,
  {
    pointerId,
    pointerType = "mouse",
    shiftKey = false,
  }: {
    pointerId: number;
    pointerType?: "mouse" | "pen" | "touch";
    shiftKey?: boolean;
  },
) {
  await fireEvent.pointerDown(button, { pointerId, pointerType });
  await fireEvent.click(button, { detail: 1, shiftKey });
}

beforeEach(() => {
  localStorage.clear();
  pathsMock.base = "";
  reviewProposals = [];
  deferredCaptures = [];
  focusSlides = [];
  reclassifications = [];
  window.history.replaceState({}, "", "/review");
  afterNavigateCallbacks.length = 0;
  apiMock.mockReset();
  notifyMock.mockReset();
  replaceStateMock.mockClear();
  gotoMock.mockClear();
  newUuidMock.mockReset();
  newUuidMock.mockReturnValue("test-operation");
  apiMock.mockImplementation(
    async (path: string, options?: { json?: { actions?: unknown[] } }) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path.startsWith("/review?node_id=")) {
        const nodeId = decodeURIComponent(
          path.slice("/review?node_id=".length).split("&")[0] ?? "",
        );
        return {
          proposals: reviewProposals.filter(
            (candidate) => candidate.node_id === nodeId,
          ),
          affected_record_count: 1,
        };
      }
      if (
        path === "/review/captures?limit=20" ||
        path === "/review/captures?limit=50"
      ) {
        return { captures: deferredCaptures };
      }
      if (path.startsWith("/review/focus?")) {
        return { slides: focusSlides, next_cursor: null };
      }
      if (path.startsWith("/reclassifications?")) {
        return { reclassifications };
      }
      if (path === "/review/decisions") {
        return {
          operation_id: "test-operation",
          decided: options?.json?.actions?.length ?? 0,
          affected_node_ids: ["node-1"],
        };
      }
      throw new Error(`Unexpected API request: ${path}`);
    },
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("review identity and route resolution", () => {
  const moneySchema = {
    type: "object",
    required: ["amount", "currency", "basis"],
    properties: {
      amount: { type: "string" },
      currency: { type: "string" },
      basis: {
        type: "string",
        enum: ["user_provided", "evidence", "estimate"],
      },
    },
  };

  it("keeps the estimate basis when a resale suggestion is edited and accepted", async () => {
    const candidate = proposal("money-proposal", "resale_value", "attribute");
    candidate.value_type = "json";
    candidate.value_schema = moneySchema;
    candidate.value = { amount: "125.00", currency: "PLN", basis: "estimate" };
    reviewProposals = [candidate];
    render(ReviewPage);
    expect(await screen.findByText("125.00 PLN · Estimate")).toBeTruthy();
    await fireEvent.click(
      screen.getByRole("button", { name: "Edit resale_value suggestion" }),
    );
    await fireEvent.input(
      screen.getByRole("textbox", { name: "Resale value amount" }),
      {
        target: { value: "123456789012.1234" },
      },
    );
    await fireEvent.input(
      screen.getByRole("textbox", { name: "Resale value notes" }),
      {
        target: { value: "Approximate, used condition." },
      },
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Save & accept" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/review/decisions",
        expect.objectContaining({
          json: expect.objectContaining({
            actions: [
              expect.objectContaining({
                proposal_id: "money-proposal",
                edited_value: {
                  amount: "123456789012.1234",
                  currency: "PLN",
                  basis: "estimate",
                  notes: "Approximate, used condition.",
                },
              }),
            ],
          }),
        }),
      ),
    );
  });

  it("saves a pinned value through Focus properties and rejects a missing currency locally", async () => {
    focusSlides = [focusSlide("money")];
    const definition = attributeDefinition("resale_value", {
      display_name: "Resale value",
      value_type: "json",
      value_schema: moneySchema,
    });
    const original = apiMock.getMockImplementation();
    apiMock.mockImplementation(async (path: string, options?: unknown) => {
      if (path === "/nodes/node-money") return nodeDetail("money");
      if (path === "/metadata/attribute-definitions?kind_key=item")
        return [definition];
      if (path === "/nodes/node-money/attributes/resale_value")
        return nodeDetail("money", { version: 2 });
      return original?.(path, options);
    });
    window.history.replaceState({}, "", "/review?queue=captures&focus=1");
    render(ReviewPage);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Edit properties" }),
    );
    await fireEvent.input(
      await screen.findByRole("textbox", { name: "Resale value amount" }),
      {
        target: { value: "79.90" },
      },
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Save Resale value" }),
    );
    await waitFor(() =>
      expect(
        screen
          .getAllByRole("alert")
          .some((alert) => alert.textContent?.includes("currency")),
      ).toBe(true),
    );
    expect(
      apiMock.mock.calls.some(
        ([path]) => path === "/nodes/node-money/attributes/resale_value",
      ),
    ).toBe(false);
    await fireEvent.input(
      screen.getByRole("textbox", { name: "Resale value currency" }),
      {
        target: { value: "eur" },
      },
    );
    await fireEvent.change(
      screen.getByRole("combobox", { name: "Resale value source basis" }),
      {
        target: { value: "estimate" },
      },
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Save Resale value" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/nodes/node-money/attributes/resale_value",
        expect.objectContaining({
          method: "PUT",
          json: expect.objectContaining({
            expected_version: 1,
            expected_definition_id: definition.id,
            expected_definition_revision: 1,
            value: { amount: "79.90", currency: "EUR", basis: "estimate" },
          }),
        }),
      ),
    );
  });

  it("resolves Focus links and history once under a base while preserving authoritative media URLs", async () => {
    pathsMock.base = "/pandary";
    focusSlides = [focusSlide("routing")];
    window.history.replaceState({}, "", "/pandary/review?keep=1#evidence");
    render(ReviewPage);
    await fireEvent.click(screen.getByRole("button", { name: "To classify" }));
    await fireEvent.click(
      await screen.findByRole("button", { name: "Open Focus review" }),
    );
    focusSlides = [focusSlide("routing", { node_state: "ready" })];
    await fireEvent.click(screen.getByRole("button", { name: "All editable" }));
    const item = await screen.findByRole("link", { name: "Open record" });
    expect(item.getAttribute("href")).toBe("/pandary/catalogue/node-routing");
    expect(window.location.pathname).toBe("/pandary/review");
    expect(new URLSearchParams(window.location.search).get("keep")).toBe("1");
    expect(new URLSearchParams(window.location.search).get("focus")).toBe("1");
    expect(window.location.hash).toBe("#evidence");
    const media = screen.getByAltText("Captured evidence 1").closest("a");
    expect(media?.getAttribute("href")).toBe(
      "/api/v1/media/assets/media-routing",
    );
    expect(media?.getAttribute("rel")).toBe("external");
  });

  it("keeps proposal enum editing usable with duplicate and non-string schema values", async () => {
    const candidate = proposal("enum-proposal", "size");
    candidate.value_type = "enum";
    candidate.value_schema = { enum: ["Small", "Small", 7, "Large"] };
    candidate.value = "Small";
    reviewProposals = [candidate];
    render(ReviewPage);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Edit size suggestion" }),
    );
    const select = screen.getByRole("combobox", { name: "Edit size value" });
    expect(within(select).getAllByRole("option")).toHaveLength(2);
    await fireEvent.change(select, { target: { value: "Large" } });
    await fireEvent.click(
      screen.getByRole("button", { name: "Save & accept" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/review/decisions",
        expect.objectContaining({
          json: expect.objectContaining({
            actions: [
              expect.objectContaining({
                proposal_id: "enum-proposal",
                edited_value: "Large",
              }),
            ],
          }),
        }),
      ),
    );
  });

  it("keeps Focus enum properties usable with duplicate and non-string schema values", async () => {
    focusSlides = [focusSlide("enum")];
    const original = apiMock.getMockImplementation();
    apiMock.mockImplementation(async (path: string, options?: unknown) => {
      if (path === "/nodes/node-enum") return nodeDetail("enum");
      if (path === "/metadata/attribute-definitions?kind_key=item")
        return [
          attributeDefinition("colour", {
            display_name: "Colour",
            value_type: "enum",
            value_schema: { enum: ["Red", "Red", 3, "Blue"] },
          }),
        ];
      return original?.(path, options);
    });
    window.history.replaceState({}, "", "/review?queue=captures&focus=1");
    render(ReviewPage);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Edit properties" }),
    );
    const select = await screen.findByRole("combobox", { name: "Colour" });
    expect(
      within(select)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["Not set", "Red", "Blue"]);
    await fireEvent.input(select, { target: { value: "Blue" } });
    expect((select as HTMLSelectElement).value).toBe("Blue");
  });
});

describe("review manual and proposal splits", () => {
  function installSplitApi(
    detail: NodeDetail,
    kinds: NodeKind[] = [detail.kind],
  ): void {
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/review?limit=200") {
          return {
            proposals: reviewProposals,
            affected_record_count: 1,
          };
        }
        if (path === "/nodes/kinds") return kinds;
        if (path === `/nodes/${detail.id}`) return detail;
        if (
          path === `/nodes/${detail.id}/split` &&
          options?.method === "POST"
        ) {
          return {
            event_id: "split-event-1",
            operation_id: "split-operation-1",
            event_type: "split",
            source_node_ids: [detail.id],
            result_node_ids: ["result-1", "result-2"],
            target_node_id: null,
          };
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
  }

  it("offers a proposal-free manual split only after the live leaf is eligible", async () => {
    const source = nodeDetail("1", {
      attributes: [
        {
          id: "quantity-one",
          key: "quantity",
          display_name: "Quantity",
          value: 1,
          source_kind: "user",
          confidence: null,
          review_state: "accepted",
        },
      ],
    });
    reviewProposals = [proposal("proposal-title", "title")];
    let uuid = 0;
    newUuidMock.mockImplementation(() => `test-operation-${++uuid}`);
    installSplitApi(source);
    render(ReviewPage);

    const entry = await screen.findByRole("button", {
      name: "Split into items",
    });
    await fireEvent.click(entry);
    expect(
      await screen.findByRole("heading", {
        name: "Create separate item records",
      }),
    ).toBeTruthy();

    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/nodes/node-1/split",
        expect.objectContaining({
          method: "POST",
          json: expect.objectContaining({
            inherit_source_facts: false,
          }),
        }),
      ),
    );
    const summary = await screen.findByRole("region", {
      name: "Split completed",
    });
    expect(
      within(summary).getByRole("link", { name: "Open result result-1" }),
    ).toBeTruthy();
    expect(
      within(summary).getByText(/No crop preparation was requested/i),
    ).toBeTruthy();
  });

  it("disables ordinary review decisions and selection while a split submission is in flight", async () => {
    const source = nodeDetail("1", {
      attributes: [
        {
          id: "quantity-one",
          key: "quantity",
          display_name: "Quantity",
          value: 1,
          source_kind: "user",
          confidence: null,
          review_state: "accepted",
        },
      ],
    });
    reviewProposals = [proposal("proposal-title", "title")];
    let uuid = 0;
    newUuidMock.mockImplementation(() => `slow-split-operation-${++uuid}`);
    let resolveSplit:
      | ((result: {
          event_id: string;
          operation_id: string;
          event_type: string;
          source_node_ids: string[];
          result_node_ids: string[];
          target_node_id: null;
        }) => void)
      | undefined;
    let decisionRequests = 0;
    apiMock.mockImplementation(
      (
        path: string,
        options?: {
          method?: string;
          json?: { actions?: unknown[] };
        },
      ) => {
        if (path === "/review?limit=200") {
          return Promise.resolve({
            proposals: reviewProposals,
            affected_record_count: 1,
          });
        }
        if (path === "/nodes/kinds") return Promise.resolve([source.kind]);
        if (path === `/nodes/${source.id}`) return Promise.resolve(source);
        if (
          path === `/nodes/${source.id}/split` &&
          options?.method === "POST"
        ) {
          return new Promise((resolve) => {
            resolveSplit = resolve;
          });
        }
        if (path === "/review/decisions") {
          decisionRequests += 1;
          return Promise.resolve({
            operation_id: "decision-operation",
            decided: options?.json?.actions?.length ?? 0,
            affected_node_ids: [source.id],
          });
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Split into items" }),
    );
    await screen.findByRole("heading", {
      name: "Create separate item records",
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );
    await waitFor(() => expect(resolveSplit).toBeDefined());

    const acceptCompatible = screen.getByRole("button", {
      name: "Accept compatible",
    });
    const selectTitle = screen.getByRole("button", { name: "Select title" });
    expect((acceptCompatible as HTMLButtonElement).disabled).toBe(true);
    expect((selectTitle as HTMLButtonElement).disabled).toBe(true);

    await fireEvent.click(acceptCompatible);
    await fireEvent.click(selectTitle);
    expect(decisionRequests).toBe(0);

    resolveSplit?.({
      event_id: "split-event-1",
      operation_id: "split-operation-1",
      event_type: "split",
      source_node_ids: [source.id],
      result_node_ids: ["result-1", "result-2"],
      target_node_id: null,
    });
    expect(
      await screen.findByRole("region", { name: "Split completed" }),
    ).toBeTruthy();
    expect(decisionRequests).toBe(0);
  });

  it("uses the same editor and carries a model proposal ID only for a proposed split", async () => {
    const source = nodeDetail("1", {
      attributes: [
        {
          id: "quantity-one",
          key: "quantity",
          display_name: "Quantity",
          value: 1,
          source_kind: "user",
          confidence: null,
          review_state: "accepted",
        },
      ],
    });
    const suggested = proposal(
      "proposal-split",
      "decomposition",
      "decomposition",
    );
    suggested.value = [
      { title: "Wrench", quantity: 1 },
      { title: "Tape measure", quantity: 1 },
    ];
    reviewProposals = [suggested];
    let uuid = 0;
    newUuidMock.mockImplementation(() => `test-operation-${++uuid}`);
    installSplitApi(source);
    render(ReviewPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Review split" }),
    );
    expect(
      await screen.findByRole("heading", { name: "Review suggested items" }),
    ).toBeTruthy();
    expect(screen.getByDisplayValue("Wrench")).toBeTruthy();
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/nodes/node-1/split",
        expect.objectContaining({
          json: expect.objectContaining({
            proposal_id: "proposal-split",
            parts: expect.arrayContaining([
              expect.objectContaining({ proposal_position: 0 }),
            ]),
          }),
        }),
      ),
    );
  });

  it("preserves each proposal item's kind and available model-selected image", async () => {
    const source = nodeDetail("1", {
      observations: [
        {
          id: "observation-1",
          kind: "photo",
          raw_user_text: null,
          barcode_value: null,
          captured_at: null,
          received_at: "2026-08-14T00:00:00Z",
          media: [
            {
              id: "image-book",
              mime_type: "image/jpeg",
              byte_size: 1,
              width: 4000,
              height: 3000,
              role: "original",
              position: 0,
              url: "/media/image-book",
            },
            {
              id: "image-tool",
              mime_type: "image/jpeg",
              byte_size: 1,
              width: 4000,
              height: 3000,
              role: "original",
              position: 1,
              url: "/media/image-tool",
            },
          ],
        },
      ],
    });
    const bookKind: NodeKind = {
      ...source.kind,
      id: "kind-book",
      key: "book",
      display_name: "Book",
    };
    const suggested = proposal(
      "proposal-mixed",
      "decomposition",
      "decomposition",
    );
    suggested.value = [
      {
        title: "Field guide",
        kind_key: "book",
        media_asset_ids: ["image-book"],
        crop: {
          source_media_id: "image-book",
          rect: { x: "0.1", y: "0.2", width: "0.5", height: "0.6" },
          coordinate_space: "normalized_orientation_v1",
        },
      },
      {
        title: "Tape measure",
        kind_key: "item",
        media_asset_ids: ["missing-image", "image-tool"],
        crop: {
          source_media_id: "missing-image",
          rect: { x: 0.1, y: 0.2, width: 0.5, height: 0.6 },
          coordinate_space: "normalized_orientation_v1",
        },
      },
    ];
    reviewProposals = [suggested];
    let uuid = 0;
    newUuidMock.mockImplementation(() => `mixed-operation-${++uuid}`);
    installSplitApi(source, [source.kind, bookKind]);
    render(ReviewPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Review split" }),
    );
    expect(
      (await screen.findAllByRole("combobox", { name: "Kind" })).map(
        (element) => (element as HTMLSelectElement).value,
      ),
    ).toEqual(["book", "item"]);
    const cropSource = screen.getAllByRole("combobox", {
      name: "Crop source photo",
    })[0] as HTMLSelectElement;
    expect([...cropSource.options].map((option) => option.value)).toEqual([
      "",
      "image-book",
    ]);
    expect(
      screen.queryByRole("button", {
        name: "Use original photo 2 for result 1",
      }),
    ).toBeNull();
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );

    await waitFor(() => {
      const call = apiMock.mock.calls.find(
        ([path, options]) =>
          path === "/nodes/node-1/split" && options?.method === "POST",
      );
      expect(call?.[1]?.json?.parts).toEqual(
        expect.arrayContaining([
          expect.objectContaining({
            proposal_position: 0,
            kind_key: "book",
            representative_media_id: null,
            crop: {
              source_media_id: "image-book",
              rect: { x: 0.1, y: 0.2, width: 0.5, height: 0.6 },
              coordinate_space: "normalized_orientation_v1",
            },
          }),
          expect.objectContaining({
            proposal_position: 1,
            kind_key: "item",
            representative_media_id: "image-tool",
          }),
        ]),
      );
    });
    const summary = await screen.findByRole("region", {
      name: "Split completed",
    });
    expect(
      within(summary).getByText(
        /Crop preparation continues only for the 1 result submitted with crop/i,
      ),
    ).toBeTruthy();
  });

  it("keeps an open split draft when other manual or proposal triggers are activated", async () => {
    const source = nodeDetail("1");
    const title = proposal("proposal-title", "title");
    const decomposition = proposal(
      "proposal-decomposition",
      "decomposition",
      "decomposition",
    );
    decomposition.value = [{ title: "First item" }, { title: "Second item" }];
    const otherRecord = proposal("proposal-other", "title");
    otherRecord.node_id = "node-2";
    otherRecord.node_title = "Another record";
    reviewProposals = [title, decomposition, otherRecord];
    let uuid = 0;
    newUuidMock.mockImplementation(() => `draft-operation-${++uuid}`);
    installSplitApi(source);
    render(ReviewPage);

    const manualTriggers = await screen.findAllByRole("button", {
      name: "Split into items",
    });
    await fireEvent.click(manualTriggers[0]!);
    expect(
      await screen.findByRole("heading", {
        name: "Create separate item records",
      }),
    ).toBeTruthy();

    const firstName = screen.getAllByRole("textbox", { name: "Name" })[0]!;
    await fireEvent.input(firstName, { target: { value: "Keep this draft" } });
    for (const trigger of screen.getAllByRole("button", {
      name: "Split into items",
    })) {
      expect((trigger as HTMLButtonElement).disabled).toBe(true);
    }
    const proposalTrigger = screen.getByRole("button", {
      name: "Review split",
    });
    expect((proposalTrigger as HTMLButtonElement).disabled).toBe(true);

    await fireEvent.click(proposalTrigger);
    expect(screen.getByDisplayValue("Keep this draft")).toBeTruthy();
    expect(
      screen.getByRole("heading", { name: "Create separate item records" }),
    ).toBeTruthy();
  });

  it("claims a split opening before awaiting detail so a second trigger cannot overwrite it", async () => {
    const firstSource = nodeDetail("1");
    const secondSource = nodeDetail("2");
    const firstProposal = proposal("proposal-first", "title");
    const secondProposal = proposal("proposal-second", "title");
    secondProposal.node_id = secondSource.id;
    secondProposal.node_title = "Second record";
    reviewProposals = [firstProposal, secondProposal];
    let resolveFirstDetail: ((detail: NodeDetail) => void) | undefined;
    const nodeRequests: string[] = [];
    let uuid = 0;
    newUuidMock.mockImplementation(() => `opening-operation-${++uuid}`);
    apiMock.mockImplementation((path: string) => {
      if (path === "/review?limit=200") {
        return Promise.resolve({
          proposals: reviewProposals,
          affected_record_count: 2,
        });
      }
      if (path === "/nodes/kinds") return Promise.resolve([firstSource.kind]);
      if (path === `/nodes/${firstSource.id}`) {
        nodeRequests.push(firstSource.id);
        return new Promise<NodeDetail>((resolve) => {
          resolveFirstDetail = resolve;
        });
      }
      if (path === `/nodes/${secondSource.id}`) {
        nodeRequests.push(secondSource.id);
        return Promise.resolve(secondSource);
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    const triggers = await screen.findAllByRole("button", {
      name: "Split into items",
    });
    await fireEvent.click(triggers[0]!);
    await waitFor(() => expect(nodeRequests).toEqual([firstSource.id]));
    await fireEvent.click(triggers[1]!);

    expect(nodeRequests).toEqual([firstSource.id]);
    for (const trigger of screen.getAllByRole("button", {
      name: "Split into items",
    })) {
      expect((trigger as HTMLButtonElement).disabled).toBe(true);
    }

    resolveFirstDetail?.(firstSource);
    expect(
      await screen.findByRole("heading", {
        name: "Create separate item records",
      }),
    ).toBeTruthy();
    expect(screen.getByDisplayValue("Unclassified photo 1 · 1")).toBeTruthy();
    expect(nodeRequests).toEqual([firstSource.id]);
  });
});

describe("review selection", () => {
  it("uses the visible stable-ID order for pointer Shift ranges and keeps prior selections", async () => {
    reviewProposals = [
      proposal("proposal-alpha", "alpha"),
      proposal("proposal-bravo", "bravo"),
      proposal("proposal-charlie", "charlie"),
      proposal("proposal-delta", "delta"),
    ];
    render(ReviewPage);

    await screen.findByRole("button", { name: "Select alpha" });
    await pointerSelect(selectionButton("alpha"), { pointerId: 1 });
    await pointerSelect(selectionButton("delta"), { pointerId: 2 });
    await pointerSelect(selectionButton("bravo"), {
      pointerId: 3,
      shiftKey: true,
    });

    expect(screen.getByText("4 selected")).toBeTruthy();
    for (const fieldKey of ["alpha", "bravo", "charlie", "delta"]) {
      expect(selectionButton(fieldKey).getAttribute("aria-pressed")).toBe(
        "true",
      );
    }
  });

  it("keeps keyboard and touch activation as ordinary toggles", async () => {
    reviewProposals = [
      proposal("proposal-alpha", "alpha"),
      proposal("proposal-bravo", "bravo"),
      proposal("proposal-charlie", "charlie"),
    ];
    render(ReviewPage);

    await screen.findByRole("button", { name: "Select alpha" });
    await pointerSelect(selectionButton("alpha"), { pointerId: 1 });
    const charlie = selectionButton("charlie");
    await fireEvent.keyDown(charlie, { key: "Enter", shiftKey: true });
    await fireEvent.click(charlie, { detail: 0, shiftKey: true });

    expect(screen.getByText("2 selected")).toBeTruthy();
    expect(selectionButton("bravo").getAttribute("aria-pressed")).toBe("false");

    await pointerSelect(selectionButton("bravo"), {
      pointerId: 2,
      pointerType: "touch",
      shiftKey: true,
    });
    expect(screen.getByText("3 selected")).toBeTruthy();
  });

  it("safely falls back to an ordinary toggle when the anchor is filtered out", async () => {
    reviewProposals = [
      proposal("proposal-alpha", "alpha"),
      proposal("proposal-bravo", "bravo", "tag"),
      proposal("proposal-charlie", "charlie", "tag"),
    ];
    render(ReviewPage);

    await screen.findByRole("button", { name: "Select alpha" });
    await pointerSelect(selectionButton("alpha"), { pointerId: 1 });
    await fireEvent.change(screen.getByDisplayValue("Every proposal type"), {
      target: { value: "tag" },
    });
    await pointerSelect(selectionButton("charlie"), {
      pointerId: 2,
      shiftKey: true,
    });

    expect(screen.getByText("2 selected")).toBeTruthy();
    expect(selectionButton("bravo").getAttribute("aria-pressed")).toBe("false");
    expect(selectionButton("charlie").getAttribute("aria-pressed")).toBe(
      "true",
    );
  });

  it("surfaces the server's 100-action limit and disables oversized bulk actions", async () => {
    reviewProposals = Array.from({ length: 101 }, (_, index) =>
      proposal(`proposal-${index + 1}`, `field-${index + 1}`),
    );
    render(ReviewPage);

    const toolbar = within(
      await screen.findByLabelText("Review filters and selection"),
    );
    await fireEvent.click(
      toolbar.getByRole("button", { name: /^Select all \d+$/ }),
    );
    const bulkActions = within(screen.getByLabelText("Bulk review actions"));
    const limit = bulkActions.getByRole("status");
    expect(limit.textContent).toContain(
      "The server can decide up to 100 suggestions per action.",
    );
    for (const label of ["Reject", "Accept"]) {
      const action = bulkActions.getByRole("button", { name: label });
      expect(action).toHaveProperty("disabled", true);
      expect(action.getAttribute("aria-describedby")).toBe("bulk-action-limit");
    }
    await fireEvent.click(bulkActions.getByRole("button", { name: "Accept" }));
    expect(
      apiMock.mock.calls.some(([path]) => path === "/review/decisions"),
    ).toBe(false);
  }, 10_000);
});

describe("review proposal presentation", () => {
  it("renders records twenty at a time and counts every suggestion", async () => {
    reviewProposals = Array.from({ length: 25 }, (_, index) => ({
      ...proposal(`proposal-${index}`, "title"),
      node_id: `node-${index}`,
      node_title: `Record ${index}`,
    }));
    render(ReviewPage);

    await screen.findByText("Record 0");
    expect(document.querySelectorAll(".record-group")).toHaveLength(20);
    expect(screen.getByText("Showing 20 of 25")).toBeTruthy();
    expect(screen.getByText(/25 suggestions on 25\s+records/)).toBeTruthy();
    await fireEvent.click(screen.getByRole("button", { name: "Show 5 more" }));
    expect(document.querySelectorAll(".record-group")).toHaveLength(25);
    expect(screen.queryByText(/^Showing \d+ of/)).toBeNull();
  });
  it("explains when the source did not provide calibrated confidence", async () => {
    const missingConfidence = proposal("proposal-confidence", "estimated_era");
    missingConfidence.confidence = null;
    reviewProposals = [missingConfidence];
    render(ReviewPage);

    const confidence = await screen.findByText("Confidence unavailable");
    expect(confidence).toBeTruthy();
    const explanation = screen.getByText(
      "The source did not provide calibrated confidence.",
    );
    expect(explanation.classList.contains("visually-hidden")).toBe(true);
    expect(confidence.parentElement?.getAttribute("aria-describedby")).toBe(
      "confidence-explanation-proposal-confidence",
    );
  });

  it("groups tags, displays evidence once, and keeps one clear acceptance action", async () => {
    const miniFan = proposal("proposal-mini-fan", "tag", "tag");
    miniFan.value = "mini fan";
    miniFan.evidence_media = [{ id: "evidence-one", mime_type: "image/jpeg" }];
    const portableFan = proposal("proposal-portable-fan", "tag", "tag");
    portableFan.value = "portable fan";
    portableFan.evidence_media = [
      { id: "evidence-one", mime_type: "image/jpeg" },
    ];
    reviewProposals = [
      miniFan,
      portableFan,
      proposal("proposal-title", "title"),
    ];
    render(ReviewPage);

    const tags = await screen.findByRole("group", { name: "Tags suggestions" });
    expect(
      screen.getByText("Records to review").nextElementSibling?.textContent,
    ).toBe("1");
    expect(
      screen.getByText("Loaded suggestions").nextElementSibling?.textContent,
    ).toBe("3");
    expect(within(tags).getByRole("heading", { name: "Tags" })).toBeTruthy();
    expect(document.querySelectorAll(".tag-chip")).toHaveLength(2);
    expect(
      screen.getAllByRole("link", { name: /^Enlarge evidence photo 1 of/ }),
    ).toHaveLength(1);
    expect(
      document.querySelectorAll(".proposal-row .evidence-strip"),
    ).toHaveLength(0);
    expect(screen.queryByRole("button", { name: /Good enough/i })).toBeNull();
    expect(
      screen.getAllByRole("button", { name: "Edit tag suggestion" }),
    ).toHaveLength(2);
    expect(
      screen.getAllByRole("button", { name: "Accept tag suggestion" }),
    ).toHaveLength(2);
    expect(
      screen.getAllByRole("button", { name: "Reject tag suggestion" }),
    ).toHaveLength(2);
  });

  it("keeps all loaded evidence reachable on demand without expanding the initial DOM", async () => {
    const longNote =
      `Full third source note ${"with more detail ".repeat(70)}`.trim();
    const first = proposal("proposal-evidence-one", "title");
    first.evidence_media = [{ id: "evidence-one", mime_type: "image/jpeg" }];
    first.evidence_note = "First source note";
    const second = proposal("proposal-evidence-two", "description");
    second.evidence_media = [{ id: "evidence-two", mime_type: "image/jpeg" }];
    const third = proposal("proposal-evidence-three", "colour");
    third.evidence_media = [{ id: "evidence-three", mime_type: "image/jpeg" }];
    third.evidence_note = "Second source note";
    const fourth = proposal("proposal-evidence-four", "material");
    fourth.evidence_media = [{ id: "evidence-four", mime_type: "image/jpeg" }];
    fourth.evidence_note = longNote;
    reviewProposals = [first, second, third, fourth];
    render(ReviewPage);

    const evidence = await screen.findByLabelText("Evidence for Test record");
    expect(
      within(evidence).getByText("4 loaded photos · 3 notes"),
    ).toBeTruthy();
    expect(
      within(evidence).getAllByRole("link", {
        name: /Enlarge evidence photo/,
      }),
    ).toHaveLength(3);
    expect(
      within(evidence).queryByRole("link", {
        name: /^Enlarge evidence photo 4 of/,
      }),
    ).toBeNull();
    expect(within(evidence).queryByText(longNote)).toBeNull();
    const toggle = within(evidence).getByRole("button", {
      name: "Show all loaded evidence",
    });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    const firstRow = document.querySelector(
      '[data-proposal-id="proposal-evidence-one"]',
    ) as HTMLElement;
    const secondRow = document.querySelector(
      '[data-proposal-id="proposal-evidence-two"]',
    ) as HTMLElement;
    expect(
      within(firstRow).getByLabelText("Evidence for title: 1 photo + note"),
    ).toBeTruthy();
    expect(
      within(secondRow).getByLabelText("Evidence for description: 1 photo"),
    ).toBeTruthy();

    await fireEvent.click(toggle);
    expect(
      within(evidence)
        .getByRole("button", { name: "Show compact evidence" })
        .getAttribute("aria-expanded"),
    ).toBe("true");
    expect(
      within(evidence).getAllByRole("link", {
        name: /Enlarge evidence photo/,
      }),
    ).toHaveLength(4);
    expect(within(evidence).getByText(longNote)).toBeTruthy();
    expect(
      within(evidence)
        .getByRole("link", { name: "Open full record & evidence" })
        .getAttribute("href"),
    ).toBe("/catalogue/node-1");
    expect(apiMock).toHaveBeenCalledTimes(1);
  });

  it("refreshes the server's counts after a decision and loads past the first page", async () => {
    const first = proposal("proposal-first", "first-title");
    const second = proposal("proposal-second", "second-title");
    let pending = [first, second];
    const loaded = () => pending.slice(0, 1);
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200")
        return {
          proposals: loaded(),
          pending_count: pending.length,
          affected_record_count: pending.length,
          next_cursor: pending.length > 1 ? "next" : null,
          has_more: pending.length > 1,
        };
      if (path === "/review?limit=1")
        return {
          proposals: loaded(),
          pending_count: pending.length,
          affected_record_count: pending.length,
        };
      if (path === "/review/decisions") {
        pending = pending.filter((item) => item.id !== first.id);
        return {
          operation_id: "test-operation",
          decided: 1,
          affected_node_ids: ["node-1"],
        };
      }
      if (path.startsWith("/review/captures")) return { captures: [] };
      if (path.startsWith("/review/focus?"))
        return { slides: [], next_cursor: null };
      if (path.startsWith("/reclassifications?"))
        return { reclassifications: [] };
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);
    expect(await screen.findByText("Showing 1 of 2")).toBeTruthy();
    await fireEvent.click(
      screen.getByRole("button", { name: "Accept first-title suggestion" }),
    );
    // The loaded page ran out while the server still has one: it is loaded
    // instead of the empty state.
    expect(
      await screen.findByRole("button", {
        name: "Accept second-title suggestion",
      }),
    ).toBeTruthy();
    expect(screen.queryByText(/Showing \d+ of/)).toBeNull();
    expect(screen.queryByText("Nothing needs your attention")).toBeNull();
  });

  it("loads the next page of suggestions on request", async () => {
    const first = proposal("proposal-first", "first-title");
    const second = proposal("proposal-second", "second-title");
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200")
        return {
          proposals: [first],
          pending_count: 2,
          affected_record_count: 1,
          next_cursor: "page two",
          has_more: true,
        };
      if (path === "/review?limit=200&cursor=page%20two")
        return {
          proposals: [second],
          pending_count: 2,
          affected_record_count: 1,
          next_cursor: null,
          has_more: false,
        };
      if (path.startsWith("/review/captures")) return { captures: [] };
      if (path.startsWith("/review/focus?"))
        return { slides: [], next_cursor: null };
      if (path.startsWith("/reclassifications?"))
        return { reclassifications: [] };
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);
    expect(await screen.findByText("Showing 1 of 2")).toBeTruthy();
    await fireEvent.click(screen.getByRole("button", { name: "Show more" }));
    expect(
      await screen.findByRole("button", {
        name: "Accept second-title suggestion",
      }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Accept first-title suggestion" }),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("retains the established accept, edit, and reject decision payloads", async () => {
    const accepted = proposal("proposal-accept", "accept-title");
    accepted.value = "Accepted title";
    reviewProposals = [accepted];
    render(ReviewPage);
    await screen.findByRole("button", {
      name: "Accept accept-title suggestion",
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Accept accept-title suggestion" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/review/decisions", {
        method: "POST",
        json: {
          operation_id: "test-operation",
          actions: [
            {
              proposal_id: "proposal-accept",
              subject_type: "field",
              decision: "accept",
              edited_value: undefined,
              note: null,
            },
          ],
        },
      }),
    );

    cleanup();
    apiMock.mockClear();
    const edited = proposal("proposal-edit", "title");
    edited.value = "Original title";
    reviewProposals = [edited];
    render(ReviewPage);
    await screen.findByRole("button", { name: "Edit title suggestion" });
    await fireEvent.click(
      screen.getByRole("button", { name: "Edit title suggestion" }),
    );
    await fireEvent.input(
      screen.getByRole("textbox", { name: "Edit title value" }),
      { target: { value: "Corrected title" } },
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Save & accept" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/review/decisions", {
        method: "POST",
        json: {
          operation_id: "test-operation",
          actions: [
            {
              proposal_id: "proposal-edit",
              subject_type: "field",
              decision: "edit",
              edited_value: "Corrected title",
              note: null,
            },
          ],
        },
      }),
    );

    cleanup();
    apiMock.mockClear();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const rejected = proposal("proposal-reject", "description");
    reviewProposals = [rejected];
    render(ReviewPage);
    await screen.findByRole("button", {
      name: "Reject description suggestion",
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Reject description suggestion" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/review/decisions", {
        method: "POST",
        json: {
          operation_id: "test-operation",
          actions: [
            {
              proposal_id: "proposal-reject",
              subject_type: "field",
              decision: "reject",
              edited_value: undefined,
              note: null,
            },
          ],
        },
      }),
    );
  });

  it("refuses an empty or whitespace-only numeric edit without posting or accepting", async () => {
    const candidate = proposal("quantity-proposal", "quantity", "attribute");
    candidate.value_type = "number";
    candidate.value = 3;
    candidate.value_schema = {};
    reviewProposals = [candidate];
    render(ReviewPage);
    await screen.findByRole("button", {
      name: "Edit quantity suggestion",
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Edit quantity suggestion" }),
    );
    const input = await screen.findByRole("textbox", {
      name: "Edit quantity value",
    });
    for (const value of ["", "   "]) {
      await fireEvent.input(input, { target: { value } });
      notifyMock.mockClear();
      await fireEvent.click(
        screen.getByRole("button", { name: "Save & accept" }),
      );
      expect(notifyMock).toHaveBeenCalledWith("Enter a number.", "warning");
      expect(
        apiMock.mock.calls.some(([path]) => path === "/review/decisions"),
      ).toBe(false);
      expect(
        screen.getByRole("button", { name: "Save & accept" }),
      ).toBeTruthy();
    }
  });
});

describe("deferred capture review", () => {
  async function showCaptures(): Promise<void> {
    await fireEvent.click(screen.getByRole("button", { name: "To classify" }));
  }

  it("fetches and renders one captured item with bounded evidence and the original note", async () => {
    deferredCaptures = [deferredCapture("one")];
    render(ReviewPage);

    await showCaptures();

    expect(
      await screen.findByRole("heading", { name: "Unclassified photo one" }),
    ).toBeTruthy();
    expect(screen.getByText("Capture 1 of 1 in this batch")).toBeTruthy();
    expect(screen.getByLabelText("Captured note").textContent).toContain(
      "The original captured note",
    );
    expect(
      screen.getByRole("img", { name: "Captured evidence 1" }),
    ).toBeTruthy();
    expect(
      screen.getByLabelText(/Add context for classification/),
    ).toBeTruthy();
    expect(apiMock).toHaveBeenCalledWith("/review/captures?limit=20");
    expect(document.querySelector(".deferred-capture")).toBeTruthy();
    expect(document.querySelector(".deferred-media")).toBeTruthy();
  });

  it("renders an empty deferred queue and allows a manual refresh", async () => {
    render(ReviewPage);

    await showCaptures();

    expect(
      await screen.findByRole("heading", {
        name: "No captures are waiting to classify",
      }),
    ).toBeTruthy();
    await fireEvent.click(
      screen.getByRole("button", { name: "Refresh captures" }),
    );
    expect(
      apiMock.mock.calls.filter(
        ([path]) => path === "/review/captures?limit=20",
      ),
    ).toHaveLength(2);
  });

  it("keeps proposal selection intact when the review queue is changed", async () => {
    reviewProposals = [proposal("proposal-alpha", "alpha")];
    deferredCaptures = [deferredCapture("one")];
    render(ReviewPage);

    await screen.findByRole("button", { name: "Select alpha" });
    await pointerSelect(selectionButton("alpha"), { pointerId: 1 });
    await showCaptures();
    await screen.findByRole("heading", { name: "Unclassified photo one" });
    await fireEvent.click(screen.getByRole("button", { name: "Suggestions" }));

    expect(selectionButton("alpha").getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByText("1 selected")).toBeTruthy();
  });

  it("submits a trimmed context note, advances immediately, and links the background work", async () => {
    deferredCaptures = [deferredCapture("one"), deferredCapture("two")];
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20") {
        return { captures: deferredCaptures };
      }
      if (path === "/nodes/node-one/process") {
        return {
          run_id: "run-one",
          state: "runnable",
          profile_revision_id: "profile-one",
          observation_id: "observation-one",
          reused: false,
        };
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showCaptures();
    await screen.findByRole("heading", { name: "Unclassified photo one" });
    await fireEvent.input(
      screen.getByLabelText(/Add context for classification/),
      {
        target: { value: "  This is a Bluetooth printer.  " },
      },
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Classify & next" }),
    );

    expect(apiMock).toHaveBeenCalledWith("/nodes/node-one/process", {
      method: "POST",
      json: {
        idempotency_key: "test-operation",
        observation_id: "observation-one",
        context_note: "This is a Bluetooth printer.",
      },
    });
    expect(
      await screen.findByRole("heading", { name: "Unclassified photo two" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("link", { name: "Open Activity" }).getAttribute("href"),
    ).toBe("/activity");
  });

  it("clears a draft note when refresh replaces the current capture", async () => {
    const firstCapture = deferredCapture("one");
    const replacementCapture = deferredCapture("two");
    let captureFetches = 0;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20") {
        captureFetches += 1;
        return {
          captures:
            captureFetches === 1 ? [firstCapture] : [replacementCapture],
        };
      }
      if (path === "/nodes/node-two/process") {
        return {
          run_id: "run-two",
          state: "runnable",
          profile_revision_id: "profile-one",
          observation_id: "observation-two",
          reused: false,
        };
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showCaptures();
    const context = await screen.findByLabelText(
      /Add context for classification/,
    );
    await fireEvent.input(context, {
      target: { value: "A note for the first capture" },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Refresh" }));

    expect(
      await screen.findByRole("heading", { name: "Unclassified photo two" }),
    ).toBeTruthy();
    expect(
      (
        screen.getByLabelText(
          /Add context for classification/,
        ) as HTMLTextAreaElement
      ).value,
    ).toBe("");
    await fireEvent.click(
      screen.getByRole("button", { name: "Classify & next" }),
    );
    expect(apiMock).toHaveBeenCalledWith(
      "/nodes/node-two/process",
      expect.objectContaining({
        json: expect.objectContaining({ context_note: null }),
      }),
    );
  });

  it("retains a draft note when refresh keeps the exact current capture", async () => {
    const capture = deferredCapture("one");
    deferredCaptures = [capture];
    render(ReviewPage);

    await showCaptures();
    const context = await screen.findByLabelText(
      /Add context for classification/,
    );
    await fireEvent.input(context, {
      target: { value: "Same capture context" },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Refresh" }));

    await screen.findByRole("heading", { name: "Unclassified photo one" });
    expect((context as HTMLTextAreaElement).value).toBe("Same capture context");
  });

  it("sends a null context note when it is blank", async () => {
    deferredCaptures = [deferredCapture("one")];
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20") {
        return { captures: deferredCaptures };
      }
      if (path === "/nodes/node-one/process") {
        return {
          run_id: "run-one",
          state: "runnable",
          profile_revision_id: "profile-one",
          observation_id: "observation-one",
          reused: false,
        };
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showCaptures();
    await screen.findByRole("button", { name: "Classify & next" });
    await fireEvent.input(
      screen.getByLabelText(/Add context for classification/),
      {
        target: { value: "   " },
      },
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Classify & next" }),
    );

    expect(apiMock).toHaveBeenCalledWith(
      "/nodes/node-one/process",
      expect.objectContaining({
        json: expect.objectContaining({ context_note: null }),
      }),
    );
  });

  it("skips locally without requesting a process run", async () => {
    deferredCaptures = [deferredCapture("one"), deferredCapture("two")];
    render(ReviewPage);

    await showCaptures();
    await screen.findByRole("heading", { name: "Unclassified photo one" });
    await fireEvent.click(screen.getByRole("button", { name: "Skip" }));

    expect(
      await screen.findByRole("heading", { name: "Unclassified photo two" }),
    ).toBeTruthy();
    expect(
      apiMock.mock.calls.some(([path]) => String(path).includes("/process")),
    ).toBe(false);
  });

  it("shows active processing and leaves that capture disabled", async () => {
    deferredCaptures = [
      deferredCapture("one", {
        processing_run: {
          run_id: "run-one",
          state: "running",
          active: true,
          requested_at: "2026-08-12T10:00:00Z",
          finished_at: null,
        },
      }),
    ];
    render(ReviewPage);

    await showCaptures();

    expect(await screen.findByText("Processing · running")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Classify & next" }),
    ).toHaveProperty("disabled", true);
    expect(
      screen.getByLabelText(/Add context for classification/),
    ).toHaveProperty("disabled", true);
  });

  it("retains the current capture and note after a failed request", async () => {
    deferredCaptures = [deferredCapture("one")];
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20") {
        return { captures: deferredCaptures };
      }
      if (path === "/nodes/node-one/process") {
        const error = new Error("No processing default");
        Object.assign(error, { status: 422 });
        throw error;
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showCaptures();
    const input = await screen.findByLabelText(
      /Add context for classification/,
    );
    await fireEvent.input(input, {
      target: { value: "Please identify the object." },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Classify & next" }),
    );

    expect(
      screen.getByRole("heading", { name: "Unclassified photo one" }),
    ).toBeTruthy();
    expect((input as HTMLTextAreaElement).value).toBe(
      "Please identify the object.",
    );
    expect(notifyMock).toHaveBeenCalledWith(
      "This server has no capture-processing default yet. Choose one in Settings → Processing, then try again.",
      "danger",
    );
  });
});

describe("Focus review", () => {
  async function showFocusReview(): Promise<void> {
    await fireEvent.click(screen.getByRole("button", { name: "To classify" }));
    await fireEvent.click(
      await screen.findByRole("button", { name: "Open Focus review" }),
    );
  }

  function decompositionProposal(
    overrides: Partial<FocusReviewDecompositionProposal> = {},
  ): FocusReviewDecompositionProposal {
    return {
      id: "focus-proposal-one",
      evidence_observation_id: "observation-one",
      items: [{ title: "Wrench" }, { title: "Tape measure" }],
      evidence_media_ids: ["media-one"],
      confidence: 0.9,
      source_kind: "model",
      created_at: "2026-08-12T10:00:00Z",
      ...overrides,
    };
  }

  function focusSplitResult(sourceId = "node-one") {
    return {
      event_id: "focus-split-event",
      operation_id: "focus-split-operation",
      event_type: "split",
      source_node_ids: [sourceId],
      result_node_ids: ["result-one", "result-two"],
      target_node_id: null,
    };
  }

  function focusSplitSource(id = "one"): NodeDetail {
    return nodeDetail(id, {
      observations: [
        {
          id: `observation-${id}`,
          kind: "photo",
          raw_user_text: null,
          barcode_value: null,
          captured_at: null,
          received_at: "2026-08-12T10:00:00Z",
          media: [
            {
              id: `media-${id}`,
              mime_type: "image/jpeg",
              byte_size: 1234,
              width: 4000,
              height: 3000,
              role: "original",
              position: 0,
              url: `/media/media-${id}`,
            },
            {
              id: `media-unassigned-${id}`,
              mime_type: "image/jpeg",
              byte_size: 1234,
              width: 4000,
              height: 3000,
              role: "original",
              position: 1,
              url: `/media/media-unassigned-${id}`,
            },
          ],
        },
      ],
    });
  }

  async function showNeedsReviewFocus(): Promise<void> {
    await showFocusReview();
    await fireEvent.click(screen.getByRole("button", { name: "Needs review" }));
    await screen.findByRole("button", { name: "Needs review", pressed: true });
  }

  it("uses the Later filter by default, persists it in the URL, and exits safely", async () => {
    focusSlides = [focusSlide("one")];
    render(ReviewPage);

    await showFocusReview();

    expect(
      await screen.findByRole("button", { name: "Later", pressed: true }),
    ).toBeTruthy();
    expect(apiMock).toHaveBeenCalledWith("/review/focus?filter=later&limit=20");
    const url = new URL(window.location.href);
    expect(url.searchParams.get("focus_filter")).toBe("later");
    await fireEvent.click(screen.getByRole("button", { name: "Leave Focus" }));
    expect(new URL(window.location.href).searchParams.get("focus")).toBeNull();
    expect(
      await screen.findByRole("button", { name: "Suggestions" }),
    ).toBeTruthy();
  });

  it("opens Focus evidence in the shared record-local lightbox", async () => {
    focusSlides = [focusSlide("one")];
    render(ReviewPage);

    await showFocusReview();
    const image = await screen.findByRole("img", {
      name: "Captured evidence 1",
    });
    const trigger = image.closest("a");
    expect(trigger?.getAttribute("href")).toBe(
      "/api/v1/media/assets/media-one",
    );
    await fireEvent.click(trigger!);

    const dialog = await screen.findByRole("dialog", { name: "Image preview" });
    expect(
      within(dialog).getByRole("img", { name: "Captured evidence 1" }),
    ).toBeTruthy();
    await fireEvent.click(
      within(dialog).getByRole("button", { name: "Close image preview" }),
    );
    await waitFor(() => expect(document.activeElement).toBe(trigger));
  });

  it("crops the photo on stage from Focus", async () => {
    focusSlides = [focusSlide("one")];
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(
      await screen.findByRole("button", { name: "Crop this photo" }),
    );

    const dialog = screen.getByRole("dialog", { name: "Crop this photo" });
    expect(
      within(dialog).getByRole("group", { name: "Crop area" }),
    ).toBeTruthy();
    await fireEvent.click(
      within(dialog).getByRole("button", { name: "Cancel" }),
    );
    expect(
      screen.queryByRole("dialog", { name: "Crop this photo" }),
    ).toBeNull();
  });

  it("keeps Focus shortcuts away from an open crop", async () => {
    focusSlides = [focusSlide("one"), focusSlide("two")];
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(
      await screen.findByRole("button", { name: "Crop this photo" }),
    );
    expect(
      screen.getByRole("dialog", { name: "Crop this photo" }),
    ).toBeTruthy();

    await fireEvent.keyDown(window, { key: "j" });
    expect(
      screen.getByRole("heading", { name: "Unclassified photo one" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("dialog", { name: "Crop this photo" }),
    ).toBeTruthy();
  });

  it("opens the description editor on the suggestion and saves it as the record's own", async () => {
    focusSlides = [
      focusSlide("one", {
        node_description: "A compact bit set with a long extension.",
        node_description_suggested: true,
      }),
    ];
    const patches: Array<Record<string, unknown>> = [];
    apiMock.mockImplementation(
      async (path: string, options?: { json?: Record<string, unknown> }) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/nodes/node-one" && !options)
          return nodeDetail("one", {
            description: null,
            display_description: "A compact bit set with a long extension.",
            display_description_suggested: true,
            version: 5,
          });
        if (path === "/nodes/node-one" && options?.json) {
          patches.push(options.json);
          return nodeDetail("one", {
            description: "A compact bit set with a long extension.",
            display_description: "A compact bit set with a long extension.",
            display_description_suggested: false,
            version: 6,
          });
        }
        if (path === "/locations/tree") return { nodes: [], roots: [] };
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showFocusReview();
    const edit = (await screen.findByRole("button", {
      name: "Edit current description (suggested): A compact bit set with a long extension.",
    })) as HTMLButtonElement;
    await waitFor(() => expect(edit.disabled).toBe(false));
    await fireEvent.click(edit);
    const description = (await screen.findByRole("textbox", {
      name: "Description",
    })) as HTMLTextAreaElement;
    await waitFor(() =>
      expect(description.value).toBe(
        "A compact bit set with a long extension.",
      ),
    );
    await fireEvent.keyDown(description, { key: "Enter", ctrlKey: true });

    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toMatchObject({
      expected_version: 5,
      description: "A compact bit set with a long extension.",
    });
    await waitFor(() =>
      expect(
        within(
          screen.getByRole("region", { name: "Current description" }),
        ).queryByText("Suggested"),
      ).toBeNull(),
    );
  });

  it("shows an unreviewed description as a suggestion", async () => {
    focusSlides = [
      focusSlide("one", {
        node_description: "A compact bit set with a long extension.",
        node_description_suggested: true,
      }),
    ];
    render(ReviewPage);

    await showFocusReview();
    const description = await screen.findByRole("region", {
      name: "Current description",
    });
    expect(within(description).getByText("Suggested")).toBeTruthy();
    expect(
      within(description).getByText("A compact bit set with a long extension."),
    ).toBeTruthy();
    expect(
      within(description).getByRole("button", {
        name: "Edit current description (suggested): A compact bit set with a long extension.",
      }),
    ).toBeTruthy();
  });

  it("fills the window by default, remembers the choice, and moves with J, K and Space", async () => {
    focusSlides = [focusSlide("one"), focusSlide("two")];
    render(ReviewPage);

    await showFocusReview();
    await screen.findByRole("heading", { name: "Unclassified photo one" });
    expect(
      new URL(window.location.href).searchParams.get("focus_viewport"),
    ).toBe("1");
    expect(
      document.querySelector(".focus-counter")?.textContent?.trim(),
    ).toMatch(/^1\s*of 2$/);

    await fireEvent.keyDown(window, { key: "j" });
    expect(
      await screen.findByRole("heading", { name: "Unclassified photo two" }),
    ).toBeTruthy();
    await fireEvent.keyDown(window, { key: "k" });
    expect(
      await screen.findByRole("heading", { name: "Unclassified photo one" }),
    ).toBeTruthy();
    // Space belongs to the control that has focus, except the photo's link.
    const shortcuts = screen.getByTitle("Keyboard shortcuts");
    await fireEvent.keyDown(shortcuts, { key: " " });
    expect(screen.queryByRole("dialog", { name: "Image preview" })).toBeNull();
    const photo = screen
      .getByRole("img", { name: "Captured evidence 1" })
      .closest("a")!;
    await fireEvent.keyDown(photo, { key: " " });
    const dialog = await screen.findByRole("dialog", { name: "Image preview" });
    await fireEvent.click(
      within(dialog).getByRole("button", { name: "Close image preview" }),
    );

    await fireEvent.click(
      screen.getByRole("button", { name: "Show the sidebar" }),
    );
    expect(localStorage.getItem("pandary-focus-viewport")).toBe("0");
    expect(
      new URL(window.location.href).searchParams.get("focus_viewport"),
    ).toBeNull();
  });

  it("leaves Focus when the address no longer asks for it", async () => {
    focusSlides = [focusSlide("one", { node_state: "ready" })];
    window.history.replaceState({}, "", "/review?focus=1");
    render(ReviewPage);
    await screen.findByRole("button", { name: "Later", pressed: true });

    await navigateWithinReview("/review");

    await waitFor(() =>
      expect(
        screen
          .getByRole("button", { name: "Suggestions" })
          .getAttribute("aria-pressed"),
      ).toBe("true"),
    );
    expect(
      screen.queryByRole("button", { name: "Later", pressed: true }),
    ).toBeNull();
  });

  it("reopens Focus with the last filter and window choice", async () => {
    localStorage.setItem("pandary-focus-viewport", "0");
    localStorage.setItem("pandary-focus-filter", "all_editable");
    focusSlides = [focusSlide("one", { node_state: "ready" })];
    window.history.replaceState({}, "", "/review?focus=1");
    render(ReviewPage);

    expect(
      await screen.findByRole("button", {
        name: "All editable",
        pressed: true,
      }),
    ).toBeTruthy();
    expect(apiMock).toHaveBeenCalledWith(
      "/review/focus?filter=all_editable&limit=20",
    );
    expect(
      new URL(window.location.href).searchParams.get("focus_viewport"),
    ).toBeNull();
    await fireEvent.click(screen.getByRole("button", { name: "Later" }));
    expect(localStorage.getItem("pandary-focus-filter")).toBe("later");
  });

  it("browses Find results in Focus and returns to them", async () => {
    const fallback = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string, options?: never) => {
      if (path.startsWith("/catalogue?"))
        return {
          results: [
            { id: "node-one" },
            { id: "node-gone" },
            { id: "node-two" },
          ],
          has_more: false,
        };
      if (path.startsWith("/review/focus/nodes?"))
        return {
          slides: [
            focusSlide("one", { node_state: "ready" }),
            focusSlide("two", { node_state: "ready" }),
          ],
          next_cursor: null,
          total: 2,
          skipped_node_ids: ["node-gone"],
        };
      return fallback(path, options);
    });
    const find = "search_mode=lexical&q=lamp&scope=items";
    window.history.replaceState(
      {},
      "",
      `/review?focus=1&focus_source=find&find=${encodeURIComponent(find)}`,
    );
    render(ReviewPage);

    expect(
      await screen.findByRole("heading", { name: "Unclassified photo one" }),
    ).toBeTruthy();
    expect(apiMock).toHaveBeenCalledWith(
      `/catalogue?${find}&offset=0&limit=200`,
    );
    expect(apiMock).toHaveBeenCalledWith(
      "/review/focus/nodes?node_id=node-one&node_id=node-gone&node_id=node-two",
    );
    expect(
      screen.queryByRole("group", { name: "Focus review filter" }),
    ).toBeNull();
    expect(
      screen
        .getByRole("link", { name: /Results for “lamp”/ })
        .getAttribute("href"),
    ).toBe(`/catalogue?${find}`);
    expect(
      document.querySelector(".focus-counter")?.textContent?.trim(),
    ).toMatch(/^1\s*of 2$/);
    expect(new URL(window.location.href).searchParams.get("focus_filter")).toBe(
      null,
    );

    await fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() =>
      expect(gotoMock).toHaveBeenCalledWith(`/catalogue?${find}`),
    );
  });

  it("freezes the Find results and reads past records without evidence", async () => {
    const bare = Array.from({ length: 20 }, (_, index) => `node-bare-${index}`);
    const fallback = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string, options?: never) => {
      if (path.startsWith("/catalogue?")) {
        const offset = new URLSearchParams(path.split("?")[1]).get("offset");
        return offset === "0"
          ? { results: bare.map((id) => ({ id })), has_more: true }
          : {
              results: [{ id: "node-one" }, { id: "node-bare-0" }],
              has_more: false,
            };
      }
      if (path.startsWith("/review/focus/nodes?"))
        return path.includes("node_id=node-one")
          ? { slides: [focusSlide("one", { node_state: "ready" })] }
          : { slides: [], skipped_node_ids: bare };
      return fallback(path, options);
    });
    window.history.replaceState(
      {},
      "",
      "/review?focus=1&focus_source=find&find=q%3Dlamp",
    );
    render(ReviewPage);

    expect(
      await screen.findByRole("heading", { name: "Unclassified photo one" }),
    ).toBeTruthy();
    // The list is read once, de-duplicated, then walked in batches.
    expect(apiMock).toHaveBeenCalledWith(
      "/catalogue?q=lamp&offset=0&limit=200",
    );
    expect(apiMock).toHaveBeenCalledWith(
      "/catalogue?q=lamp&offset=20&limit=200",
    );
    expect(apiMock).toHaveBeenCalledWith(
      "/review/focus/nodes?node_id=node-one",
    );
    expect(
      apiMock.mock.calls.filter(([path]) =>
        String(path).startsWith("/catalogue?"),
      ),
    ).toHaveLength(2);
  });

  it("leaves Find-backed Focus in place for the full Suggestions view", async () => {
    const fallback = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string, options?: never) => {
      if (path.startsWith("/catalogue?"))
        return { results: [{ id: "node-one" }], has_more: false };
      if (path.startsWith("/review/focus/nodes?"))
        return {
          slides: [focusSlide("one", { node_state: "needs_review" })],
        };
      if (path.startsWith("/review?node_id="))
        throw new Error("Suggestions are unavailable");
      return fallback(path, options);
    });
    window.history.replaceState(
      {},
      "",
      "/review?focus=1&focus_source=find&find=q%3Dlamp",
    );
    render(ReviewPage);

    await fireEvent.click(
      await screen.findByRole("link", { name: "Open Suggestions" }),
    );
    await waitFor(() =>
      expect(screen.queryByRole("region", { name: "Focus review" })).toBeNull(),
    );
    expect(gotoMock).not.toHaveBeenCalled();
    const url = new URL(window.location.href);
    for (const key of ["focus", "focus_source", "find", "focus_viewport"])
      expect(url.searchParams.has(key)).toBe(false);
  });

  it("leaves the arrow keys to a focused audio player and still moves on J", async () => {
    focusSlides = [focusSlide("one"), focusSlide("two")];
    window.history.replaceState({}, "", "/review?focus=1&focus_filter=later");
    render(ReviewPage);
    await screen.findByRole("heading", { name: "Unclassified photo one" });
    const player = document.createElement("audio");
    player.controls = true;
    document.body.append(player);

    await fireEvent.keyDown(player, { key: "ArrowRight" });
    expect(
      screen.getByRole("heading", { name: "Unclassified photo one" }),
    ).toBeTruthy();

    await fireEvent.keyDown(player, { key: "j" });
    expect(
      await screen.findByRole("heading", { name: "Unclassified photo two" }),
    ).toBeTruthy();
    player.remove();
  });

  it("keeps viewport mode URL-owned and suppresses shortcuts while keyboard help is open", async () => {
    focusSlides = [focusSlide("one"), focusSlide("two")];
    window.history.replaceState(
      {},
      "",
      "/review?queue=captures&focus=1&focus_filter=later&focus_viewport=1",
    );
    render(ReviewPage);

    expect(
      await screen.findByRole("button", { name: "Later", pressed: true }),
    ).toBeTruthy();
    expect(
      screen
        .getByRole("button", { name: "Show the sidebar" })
        .getAttribute("aria-pressed"),
    ).toBe("true");
    await fireEvent.click(screen.getByTitle("Keyboard shortcuts"));
    await fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(
      screen.getByRole("heading", { name: "Unclassified photo one" }),
    ).toBeTruthy();
    await fireEvent.click(
      screen.getByRole("button", { name: "Show the sidebar" }),
    );
    expect(
      new URL(window.location.href).searchParams.get("focus_viewport"),
    ).toBeNull();
  });

  it("submits the exact Focus proposal ID and bounded suggested parts", async () => {
    const source = focusSplitSource();
    const slide = focusSlide("one", {
      node_state: "needs_review",
      decomposition_proposal: decompositionProposal({
        items: [
          {
            title: "Field guide",
            kind_key: "book",
            media_asset_ids: ["media-one"],
            crop: {
              source_media_id: "media-one",
              rect: { x: "0.1", y: "0.2", width: "0.5", height: "0.6" },
              coordinate_space: "normalized_orientation_v1",
            },
          },
          {
            title: "Tape measure",
            kind_key: "item",
            media_asset_ids: ["missing"],
            crop: {
              source_media_id: "media-one",
              rect: { x: 0.1, y: 0.2, width: 0.5, height: 0.6 },
              coordinate_space: "normalized_orientation_v1",
            },
          },
        ],
      }),
    });
    const bookKind: NodeKind = {
      ...source.kind,
      id: "kind-book",
      key: "book",
      display_name: "Book",
    };
    let uuid = 0;
    newUuidMock.mockImplementation(() => `focus-proposal-operation-${++uuid}`);
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: [], next_cursor: null };
        if (path === "/review/focus?filter=needs_review&limit=20") {
          return { slides: [slide], next_cursor: null };
        }
        if (path === "/nodes/node-one") return source;
        if (path === "/nodes/kinds") return [source.kind, bookKind];
        if (path === "/nodes/node-one/split" && options?.method === "POST") {
          return focusSplitResult();
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showNeedsReviewFocus();
    await fireEvent.click(screen.getByRole("button", { name: "Review split" }));
    expect(
      await screen.findByRole("heading", { name: "Review suggested items" }),
    ).toBeTruthy();
    expect(
      screen
        .getAllByRole("combobox", { name: "Kind" })
        .map((element) => (element as HTMLSelectElement).value),
    ).toEqual(["book", "item"]);
    const cropSource = screen.getAllByRole("combobox", {
      name: "Crop source photo",
    })[0] as HTMLSelectElement;
    expect([...cropSource.options].map((option) => option.value)).toEqual([
      "",
      "media-one",
    ]);
    expect(
      screen.queryByRole("button", {
        name: "Use original photo 2 for result 1",
      }),
    ).toBeNull();
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/nodes/node-one/split",
        expect.objectContaining({
          method: "POST",
          json: expect.objectContaining({
            proposal_id: "focus-proposal-one",
            parts: expect.arrayContaining([
              expect.objectContaining({
                proposal_position: 0,
                kind_key: "book",
                representative_media_id: null,
                crop: {
                  source_media_id: "media-one",
                  rect: { x: 0.1, y: 0.2, width: 0.5, height: 0.6 },
                  coordinate_space: "normalized_orientation_v1",
                },
              }),
            ]),
          }),
        }),
      ),
    );
    const splitCall = apiMock.mock.calls.find(
      ([path, options]) =>
        path === "/nodes/node-one/split" && options?.method === "POST",
    );
    const omittedCropPart = splitCall?.[1]?.json.parts.find(
      (part: { proposal_position?: number }) => part.proposal_position === 1,
    );
    expect(omittedCropPart).toEqual(
      expect.objectContaining({ representative_media_id: null }),
    );
    expect(omittedCropPart?.crop).toBeUndefined();
  });

  it("hides Focus split actions for Later and sends manual splits without a proposal", async () => {
    const source = focusSplitSource();
    const later = focusSlide("later", { manual_split_allowed: true });
    const review = focusSlide("one", {
      node_state: "needs_review",
      manual_split_allowed: true,
    });
    let uuid = 0;
    newUuidMock.mockImplementation(() => `focus-manual-operation-${++uuid}`);
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: [later], next_cursor: null };
        if (path === "/review/focus?filter=needs_review&limit=20") {
          return { slides: [review], next_cursor: null };
        }
        if (path === "/nodes/node-one") return source;
        if (path === "/nodes/kinds") return [source.kind];
        if (path === "/nodes/node-one/split" && options?.method === "POST") {
          return focusSplitResult();
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showFocusReview();
    expect(screen.queryByRole("button", { name: "Review split" })).toBeNull();
    expect(
      screen.queryByRole("button", { name: "Split into items" }),
    ).toBeNull();
    await fireEvent.click(screen.getByRole("button", { name: "Needs review" }));
    await screen.findByRole("button", { name: "Needs review", pressed: true });
    await fireEvent.click(
      screen.getByRole("button", { name: "Split into items" }),
    );
    expect(
      await screen.findByRole("heading", {
        name: "Create separate item records",
      }),
    ).toBeTruthy();
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );

    await waitFor(() => {
      const request = apiMock.mock.calls.find(
        ([path, options]) =>
          path === "/nodes/node-one/split" && options?.method === "POST",
      );
      expect(request?.[1]?.json).not.toHaveProperty("proposal_id");
    });
  });

  it("removes a successfully split source and advances to the next Focus slide", async () => {
    const source = focusSplitSource();
    const first = focusSlide("one", {
      node_state: "needs_review",
      manual_split_allowed: true,
    });
    const second = focusSlide("two", { node_state: "needs_review" });
    let uuid = 0;
    newUuidMock.mockImplementation(() => `focus-advance-operation-${++uuid}`);
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: [], next_cursor: null };
        if (path === "/review/focus?filter=needs_review&limit=20") {
          return { slides: [first, second], next_cursor: null };
        }
        if (path === "/nodes/node-one") return source;
        if (path === "/nodes/kinds") return [source.kind];
        if (path === "/nodes/node-one/split" && options?.method === "POST") {
          return focusSplitResult();
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showNeedsReviewFocus();
    await fireEvent.click(
      screen.getByRole("button", { name: "Split into items" }),
    );
    await screen.findByRole("heading", {
      name: "Create separate item records",
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );

    const nextHeading = await screen.findByRole("heading", {
      name: "Unclassified photo two",
    });
    expect(
      screen.queryByRole("heading", { name: "Unclassified photo one" }),
    ).toBeNull();
    expect(screen.getByRole("status").textContent).toContain(
      "Created 2 catalogue records",
    );
    const summary = await screen.findByRole("region", {
      name: "Split completed",
    });
    expect(
      within(summary).getByRole("link", { name: "Open result result-one" }),
    ).toBeTruthy();
    await waitFor(() => expect(document.activeElement).toBe(nextHeading));
  });

  it("loads and selects the next Focus page after splitting the final loaded slide", async () => {
    const source = focusSplitSource();
    const first = focusSlide("one", {
      node_state: "needs_review",
      manual_split_allowed: true,
    });
    const second = focusSlide("two", { node_state: "needs_review" });
    let uuid = 0;
    newUuidMock.mockImplementation(() => `focus-boundary-operation-${++uuid}`);
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: [], next_cursor: null };
        if (path === "/review/focus?filter=needs_review&limit=20") {
          return { slides: [first], next_cursor: "next+cursor" };
        }
        if (
          path ===
          "/review/focus?filter=needs_review&limit=20&cursor=next%2Bcursor"
        ) {
          return { slides: [second], next_cursor: null };
        }
        if (path === "/nodes/node-one") return source;
        if (path === "/nodes/kinds") return [source.kind];
        if (path === "/nodes/node-one/split" && options?.method === "POST") {
          return focusSplitResult();
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showNeedsReviewFocus();
    await fireEvent.click(
      screen.getByRole("button", { name: "Split into items" }),
    );
    await screen.findByRole("heading", {
      name: "Create separate item records",
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/review/focus?filter=needs_review&limit=20&cursor=next%2Bcursor",
      ),
    );
    expect(
      await screen.findByRole("heading", { name: "Unclassified photo two" }),
    ).toBeTruthy();
    expect(
      screen.queryByRole("heading", { name: "Unclassified photo one" }),
    ).toBeNull();
  });

  it("keeps the first Focus split opening and contains navigation shortcuts until Escape cancels", async () => {
    const source = focusSplitSource();
    const slide = focusSlide("one", {
      node_state: "needs_review",
      decomposition_proposal: decompositionProposal(),
      manual_split_allowed: true,
    });
    let resolveDetail: ((detail: NodeDetail) => void) | undefined;
    let detailRequests = 0;
    let uuid = 0;
    newUuidMock.mockImplementation(() => `focus-opening-operation-${++uuid}`);
    apiMock.mockImplementation((path: string) => {
      if (path === "/review?limit=200")
        return Promise.resolve({ proposals: reviewProposals });
      if (path === "/review/captures?limit=20")
        return Promise.resolve({ captures: deferredCaptures });
      if (path === "/review/focus?filter=later&limit=20")
        return Promise.resolve({ slides: [], next_cursor: null });
      if (path === "/review/focus?filter=needs_review&limit=20") {
        return Promise.resolve({ slides: [slide], next_cursor: null });
      }
      if (path === "/nodes/kinds") return Promise.resolve([source.kind]);
      if (path === "/nodes/node-one") {
        detailRequests += 1;
        return new Promise<NodeDetail>((resolve) => {
          resolveDetail = resolve;
        });
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showNeedsReviewFocus();
    const reviewTrigger = screen.getByRole("button", { name: "Review split" });
    const manualTrigger = screen.getByRole("button", {
      name: "Split into items",
    });
    await fireEvent.click(reviewTrigger);
    await waitFor(() => expect(detailRequests).toBe(1));
    await fireEvent.click(manualTrigger);
    expect(detailRequests).toBe(1);
    expect((manualTrigger as HTMLButtonElement).disabled).toBe(true);

    resolveDetail?.(source);
    expect(
      await screen.findByRole("heading", { name: "Review suggested items" }),
    ).toBeTruthy();
    expect(
      (
        screen.getByRole("button", {
          name: "Previous record",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
    expect(
      (screen.getByRole("button", { name: "Next record" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    expect(
      (
        screen.getByRole("button", {
          name: "Open record",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
    expect(
      await fireEvent.keyDown(screen.getByRole("button", { name: "Cancel" }), {
        key: "Enter",
      }),
    ).toBe(true);
    await fireEvent.keyDown(window, { key: "ArrowRight" });
    await fireEvent.keyDown(window, { key: "n" });
    await fireEvent.keyDown(window, { key: "r" });
    await fireEvent.keyDown(window, { key: "e" });
    expect(
      screen.getByRole("heading", { name: "Review suggested items" }),
    ).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: "Title" })).toBeNull();

    await fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() =>
      expect(
        screen.queryByRole("heading", { name: "Review suggested items" }),
      ).toBeNull(),
    );
    await waitFor(() => expect(document.activeElement).toBe(reviewTrigger));
  });

  it("keeps a submitting Focus split mounted until success reconciliation finishes", async () => {
    const source = focusSplitSource();
    const first = focusSlide("one", {
      node_state: "needs_review",
      manual_split_allowed: true,
    });
    const second = focusSlide("two", { node_state: "needs_review" });
    let resolveSplit:
      ((result: ReturnType<typeof focusSplitResult>) => void) | undefined;
    let splitRequests = 0;
    let uuid = 0;
    newUuidMock.mockImplementation(() => `focus-submit-operation-${++uuid}`);
    apiMock.mockImplementation(
      (path: string, options?: { method?: string }) => {
        if (path === "/review?limit=200")
          return Promise.resolve({ proposals: reviewProposals });
        if (path === "/review/captures?limit=20") {
          return Promise.resolve({ captures: deferredCaptures });
        }
        if (path === "/review/focus?filter=later&limit=20") {
          return Promise.resolve({ slides: [], next_cursor: null });
        }
        if (path === "/review/focus?filter=needs_review&limit=20") {
          return Promise.resolve({
            slides: [first, second],
            next_cursor: null,
          });
        }
        if (path === "/nodes/node-one") return Promise.resolve(source);
        if (path === "/nodes/kinds") return Promise.resolve([source.kind]);
        if (path === "/nodes/node-one/split" && options?.method === "POST") {
          splitRequests += 1;
          return new Promise((resolve) => {
            resolveSplit = resolve;
          });
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showNeedsReviewFocus();
    await fireEvent.click(
      screen.getByRole("button", { name: "Split into items" }),
    );
    await screen.findByRole("heading", {
      name: "Create separate item records",
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );
    await waitFor(() => expect(splitRequests).toBe(1));

    await fireEvent.keyDown(window, { key: "Escape" });
    expect(
      screen.getByRole("heading", { name: "Create separate item records" }),
    ).toBeTruthy();

    resolveSplit?.(focusSplitResult());
    const nextHeading = await screen.findByRole("heading", {
      name: "Unclassified photo two",
    });
    expect(
      screen.queryByRole("heading", { name: "Unclassified photo one" }),
    ).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(nextHeading));
  });

  it("retains the Focus split draft after a version conflict", async () => {
    const source = focusSplitSource();
    const slide = focusSlide("one", {
      node_state: "needs_review",
      manual_split_allowed: true,
    });
    let detailCalls = 0;
    let uuid = 0;
    newUuidMock.mockImplementation(() => `focus-conflict-operation-${++uuid}`);
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: [], next_cursor: null };
        if (path === "/review/focus?filter=needs_review&limit=20") {
          return { slides: [slide], next_cursor: null };
        }
        if (path === "/nodes/kinds") return [source.kind];
        if (path === "/nodes/node-one") {
          detailCalls += 1;
          return { ...source, version: detailCalls >= 3 ? 2 : 1 };
        }
        if (path === "/nodes/node-one/split" && options?.method === "POST") {
          throw new ApiErrorMock("This record changed", 409, null);
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showNeedsReviewFocus();
    await fireEvent.click(
      screen.getByRole("button", { name: "Split into items" }),
    );
    await screen.findByRole("heading", {
      name: "Create separate item records",
    });
    const firstName = screen.getAllByRole("textbox", { name: "Name" })[0]!;
    await fireEvent.input(firstName, {
      target: { value: "Keep this Focus draft" },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );

    expect(
      await screen.findByText(/Your split draft is still here/),
    ).toBeTruthy();
    expect(
      (screen.getAllByRole("textbox", { name: "Name" })[0] as HTMLInputElement)
        .value,
    ).toBe("Keep this Focus draft");
  });

  it("uses Later for an invalid direct-entry filter and clears Focus URL state on exit", async () => {
    focusSlides = [focusSlide("one")];
    window.history.replaceState(
      {},
      "",
      "/review?queue=captures&focus=1&focus_filter=not-a-filter",
    );
    render(ReviewPage);

    expect(
      await screen.findByRole("button", { name: "Later", pressed: true }),
    ).toBeTruthy();
    expect(apiMock).toHaveBeenCalledWith("/review/focus?filter=later&limit=20");
    expect(new URL(window.location.href).searchParams.get("focus_filter")).toBe(
      "later",
    );
    await fireEvent.click(screen.getByRole("button", { name: "Leave Focus" }));
    const url = new URL(window.location.href);
    expect(url.searchParams.get("queue")).toBe("captures");
    expect(url.searchParams.get("focus")).toBeNull();
    expect(url.searchParams.get("focus_filter")).toBeNull();
  });

  it("names a record by its suggested title and its place by the full path", async () => {
    const bagKind = {
      ...locationTree().nodes[0]!.kind,
      id: "kind-bag",
      key: "bag",
      display_name: "Bag",
      suggests_children: false,
      is_structural: false,
    };
    const tree = locationTree();
    tree.nodes.push({
      id: "bag-blue",
      parent_id: "place-home",
      name: "Blue bag",
      kind: bagKind,
      record_state: "ready",
      version: 1,
      direct_child_count: 1,
      holds_items: true,
      is_container: true,
    });
    focusSlides = [
      focusSlide("bits", {
        node_state: "needs_review",
        node_title: "Screwdriver bit set",
        node_title_suggested: true,
        parent_id: "bag-blue",
      }),
    ];
    const original = apiMock.getMockImplementation();
    apiMock.mockImplementation(async (path: string, options?: unknown) => {
      if (path === "/locations/tree?include_items=false") return tree;
      if (path === "/nodes/node-bits" && !options)
        return nodeDetail("bits", { parent_id: "bag-blue" });
      return original?.(path, options);
    });
    render(ReviewPage);
    await showFocusReview();

    expect(
      await screen.findByRole("heading", { name: "Screwdriver bit set" }),
    ).toBeTruthy();
    expect(screen.getByText("Suggested name")).toBeTruthy();
    const placement = await screen.findByRole("button", {
      name: /Placement Home › Blue bag/,
    });
    await fireEvent.click(placement);
    const picker = await screen.findByRole("combobox", {
      name: "Put this item in",
    });
    // A bag promoted to hold things is a destination like any place.
    expect(
      within(picker).getByRole("option", { name: /Blue bag/ }),
    ).toBeTruthy();
    // Opening an editor reads the record's detail, which knows only the
    // accepted name; the suggestion must stay on the heading.
    expect(
      screen.getByRole("heading", { name: "Screwdriver bit set" }),
    ).toBeTruthy();
    expect(screen.getByText("Suggested name")).toBeTruthy();
  });

  it("changes filters with a fresh traversal and URL state", async () => {
    focusSlides = [focusSlide("later")];
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20") {
        return { slides: [focusSlide("later")], next_cursor: null };
      }
      if (path === "/review/focus?filter=needs_review&limit=20") {
        return {
          slides: [focusSlide("review", { node_state: "needs_review" })],
          next_cursor: null,
        };
      }
      if (path === "/review/focus?filter=all_editable&limit=20") {
        return {
          slides: [focusSlide("ready", { node_state: "ready" })],
          next_cursor: null,
        };
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(screen.getByRole("button", { name: "Needs review" }));
    expect(
      await screen.findByRole("button", {
        name: "Needs review",
        pressed: true,
      }),
    ).toBeTruthy();
    expect(new URL(window.location.href).searchParams.get("focus_filter")).toBe(
      "needs_review",
    );
    expect(
      await screen.findByRole("link", { name: "Open Suggestions" }),
    ).toBeTruthy();
    await fireEvent.click(screen.getByRole("button", { name: "All editable" }));
    expect(
      await screen.findByRole("button", {
        name: "All editable",
        pressed: true,
      }),
    ).toBeTruthy();
    // Classified records are edited in place; no "comes next" placeholder.
    expect(screen.queryByText(/Inline editing comes next/)).toBeNull();
    expect(screen.getByRole("link", { name: "Open record" })).toBeTruthy();
  });

  it("decides a record's suggestions in place and moves on", async () => {
    focusSlides = [
      focusSlide("review", { node_state: "needs_review" }),
      focusSlide("after", { node_state: "needs_review" }),
    ];
    reviewProposals = [
      { ...proposal("proposal-title", "title"), node_id: "node-review" },
      { ...proposal("proposal-colour", "colour"), node_id: "node-review" },
    ];
    render(ReviewPage);

    await showNeedsReviewFocus();
    const panel = within(
      await screen.findByLabelText("Suggestions for this record"),
    );
    await panel.findByRole("button", { name: /^Accept Colour:/ });
    await fireEvent.click(
      panel.getByRole("button", { name: /^Reject Title:/ }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/review/decisions",
        expect.objectContaining({
          json: expect.objectContaining({
            actions: [
              expect.objectContaining({
                proposal_id: "proposal-title",
                decision: "reject",
              }),
            ],
          }),
        }),
      ),
    );
    expect(panel.queryByRole("button", { name: /^Accept Title:/ })).toBeNull();
    // The Suggestions list hears of the decision and re-reads its counts.
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/review?limit=1"),
    );

    await fireEvent.click(
      screen.getByRole("button", { name: "Accept all & next" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/review/decisions",
        expect.objectContaining({
          json: expect.objectContaining({
            actions: [
              expect.objectContaining({
                proposal_id: "proposal-colour",
                decision: "accept",
              }),
            ],
          }),
        }),
      ),
    );
    // Then on to the next record, whose own suggestions load in turn.
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/review?node_id=node-after&limit=100",
      ),
    );
  });

  it("discards a stale overlapping filter response", async () => {
    let resolveLater: ((value: unknown) => void) | undefined;
    const later = new Promise((resolve) => {
      resolveLater = resolve;
    });
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20") return later;
      if (path === "/review/focus?filter=needs_review&limit=20") {
        return {
          slides: [focusSlide("review", { node_state: "needs_review" })],
          next_cursor: null,
        };
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(screen.getByRole("button", { name: "Needs review" }));
    expect(
      await screen.findByRole("heading", { name: "Unclassified photo review" }),
    ).toBeTruthy();
    resolveLater?.({ slides: [focusSlide("stale")], next_cursor: null });
    await later;

    expect(
      screen.queryByRole("heading", { name: "Unclassified photo stale" }),
    ).toBeNull();
    expect(
      screen.getByRole("heading", { name: "Unclassified photo review" }),
    ).toBeTruthy();
  });

  it("uses opaque cursor pagination, dedupes slide IDs, and prefetches within three slides", async () => {
    const firstPage = Array.from({ length: 20 }, (_, index) =>
      focusSlide(String(index + 1)),
    );
    const laterPage = [focusSlide("20"), focusSlide("21"), focusSlide("22")];
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20") {
        return { slides: firstPage, next_cursor: "opaque+cursor=one" };
      }
      if (
        path ===
        "/review/focus?filter=later&limit=20&cursor=opaque%2Bcursor%3Done"
      ) {
        return { slides: laterPage, next_cursor: null };
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showFocusReview();
    for (let index = 0; index < 16; index += 1) {
      await fireEvent.keyDown(window, { key: "ArrowRight" });
    }
    await screen.findByRole("heading", { name: "Unclassified photo 17" });
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/review/focus?filter=later&limit=20&cursor=opaque%2Bcursor%3Done",
      ),
    );
    expect(
      document.querySelector(".focus-counter")?.textContent?.trim(),
    ).toMatch(/^17\s*of 22\+?$/);
    const rail = screen.getByLabelText("Focus review filmstrip");
    expect(rail.getAttribute("data-focus-rail-size")).toBe("9");
    expect(within(rail).getAllByRole("button")).toHaveLength(9);
    expect(
      within(rail).queryByRole("button", {
        name: "Open Unclassified photo 22",
      }),
    ).toBeNull();
  });

  it("waits for one cursor page at the Next boundary, then selects and focuses its first unseen slide", async () => {
    let resolveNextPage: ((value: unknown) => void) | undefined;
    const nextPage = new Promise((resolve) => {
      resolveNextPage = resolve;
    });
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20") {
        return { slides: [focusSlide("one")], next_cursor: "next+cursor" };
      }
      if (path === "/review/focus?filter=later&limit=20&cursor=next%2Bcursor") {
        return nextPage;
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(screen.getByRole("button", { name: "Next record" }));
    await waitFor(() =>
      expect(
        apiMock.mock.calls.filter(
          ([path]) =>
            path === "/review/focus?filter=later&limit=20&cursor=next%2Bcursor",
        ),
      ).toHaveLength(1),
    );
    expect(screen.getByRole("button", { name: "Next record" })).toHaveProperty(
      "disabled",
      true,
    );
    await fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(
      apiMock.mock.calls.filter(
        ([path]) =>
          path === "/review/focus?filter=later&limit=20&cursor=next%2Bcursor",
      ),
    ).toHaveLength(1);

    resolveNextPage?.({ slides: [focusSlide("two")], next_cursor: null });
    const heading = await screen.findByRole("heading", {
      name: "Unclassified photo two",
    });
    expect(
      document
        .querySelector("[data-focus-slide-key]")
        ?.getAttribute("data-focus-slide-key"),
    ).toBe("node-two:observation-two");
    await waitFor(() => expect(document.activeElement).toBe(heading));
  });

  it("classifies through a cursor boundary and gives the appended slide an explicit current key", async () => {
    let resolveNextPage: ((value: unknown) => void) | undefined;
    const nextPage = new Promise((resolve) => {
      resolveNextPage = resolve;
    });
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20") {
        return { slides: [focusSlide("one")], next_cursor: "next+cursor" };
      }
      if (path === "/review/focus?filter=later&limit=20&cursor=next%2Bcursor") {
        return nextPage;
      }
      if (path === "/nodes/node-one/process") {
        return {
          run_id: "run-one",
          state: "runnable",
          profile_revision_id: "profile-one",
          observation_id: "observation-one",
          reused: false,
        };
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.input(
      await screen.findByRole("textbox", { name: "AI note optional" }),
      {
        target: { value: "Note for one" },
      },
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Classify & next" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/review/focus?filter=later&limit=20&cursor=next%2Bcursor",
      ),
    );
    expect(
      screen.getByRole("heading", { name: "Unclassified photo one" }),
    ).toBeTruthy();
    expect(
      document
        .querySelector("[data-focus-slide-key]")
        ?.getAttribute("data-focus-slide-key"),
    ).toBe("node-one:observation-one");

    resolveNextPage?.({ slides: [focusSlide("two")], next_cursor: null });
    expect(
      await screen.findByRole("heading", { name: "Unclassified photo two" }),
    ).toBeTruthy();
    expect(
      document
        .querySelector("[data-focus-slide-key]")
        ?.getAttribute("data-focus-slide-key"),
    ).toBe("node-two:observation-two");
    expect(
      (
        screen.getByRole("textbox", {
          name: "AI note optional",
        }) as HTMLTextAreaElement
      ).value,
    ).toBe("");
  });

  it("restores an explicit current key when a boundary retry succeeds after classification", async () => {
    let cursorCalls = 0;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20") {
        return { slides: [focusSlide("one")], next_cursor: "next+cursor" };
      }
      if (path === "/review/focus?filter=later&limit=20&cursor=next%2Bcursor") {
        cursorCalls += 1;
        if (cursorCalls === 1) throw new Error("Cursor expired");
        return { slides: [focusSlide("two")], next_cursor: null };
      }
      if (path === "/nodes/node-one/process") {
        return {
          run_id: "run-one",
          state: "runnable",
          profile_revision_id: "profile-one",
          observation_id: "observation-one",
          reused: false,
        };
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(
      screen.getByRole("button", { name: "Classify & next" }),
    );
    expect(await screen.findByText("Cursor expired")).toBeTruthy();
    await fireEvent.click(
      screen.getByRole("button", { name: "Retry loading more" }),
    );
    expect(
      await screen.findByRole("heading", { name: "Unclassified photo two" }),
    ).toBeTruthy();
    expect(
      document
        .querySelector("[data-focus-slide-key]")
        ?.getAttribute("data-focus-slide-key"),
    ).toBe("node-two:observation-two");
  });

  it("keeps notes keyed to slide IDs through append and refreshed reordering", async () => {
    const first = focusSlide("one");
    const second = focusSlide("two");
    let firstPageCalls = 0;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20") {
        firstPageCalls += 1;
        return {
          slides: firstPageCalls === 1 ? [first, second] : [second, first],
          next_cursor: null,
        };
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.input(
      await screen.findByRole("textbox", { name: "AI note optional" }),
      {
        target: { value: "Note for one" },
      },
    );
    await fireEvent.keyDown(window, { key: "ArrowRight" });
    await screen.findByRole("heading", { name: "Unclassified photo two" });
    await fireEvent.input(
      screen.getByRole("textbox", { name: "AI note optional" }),
      {
        target: { value: "Note for two" },
      },
    );
    await fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await screen.findByRole("heading", { name: "Unclassified photo two" });
    expect(
      (
        screen.getByRole("textbox", {
          name: "AI note optional",
        }) as HTMLTextAreaElement
      ).value,
    ).toBe("Note for two");
    await fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(
      (
        (await screen.findByRole("textbox", {
          name: "AI note optional",
        })) as HTMLTextAreaElement
      ).value,
    ).toBe("Note for one");
  });

  it.each(["success", "failure"])(
    "keeps a refreshed traversal and its pending page intact after a stale cursor %s",
    async (outcome) => {
      let finishStale: ((value: unknown) => void) | undefined;
      let failStale: ((reason: Error) => void) | undefined;
      const stalePage = new Promise((resolve, reject) => {
        finishStale = resolve;
        failStale = reject;
      });
      let finishFresh: ((value: unknown) => void) | undefined;
      const freshPage = new Promise((resolve) => {
        finishFresh = resolve;
      });
      let firstPageCalls = 0;
      apiMock.mockImplementation(async (path: string) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20") {
          firstPageCalls += 1;
          return {
            slides: [
              focusSlide("one", {
                node_title:
                  firstPageCalls === 1
                    ? "Original capture"
                    : "Refreshed capture",
              }),
            ],
            next_cursor: firstPageCalls === 1 ? "stale" : "fresh",
          };
        }
        if (path === "/review/focus?filter=later&limit=20&cursor=stale")
          return stalePage;
        if (path === "/review/focus?filter=later&limit=20&cursor=fresh")
          return freshPage;
        throw new Error(`Unexpected API request: ${path}`);
      });
      render(ReviewPage);
      await showFocusReview();
      await screen.findByRole("heading", { name: "Original capture" });
      await fireEvent.input(
        screen.getByRole("textbox", { name: "AI note optional" }),
        { target: { value: "Retained note" } },
      );
      await fireEvent.click(
        screen.getByRole("button", { name: "Next record" }),
      );
      await waitFor(() =>
        expect(apiMock).toHaveBeenCalledWith(
          "/review/focus?filter=later&limit=20&cursor=stale",
        ),
      );
      await fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
      await screen.findByRole("heading", { name: "Refreshed capture" });
      await fireEvent.click(screen.getByRole("button", { name: "Load more" }));
      await screen.findByText("Loading more slides…");
      if (outcome === "success")
        finishStale?.({
          slides: [focusSlide("stale")],
          next_cursor: "old-followup",
        });
      else failStale?.(new Error("Stale cursor failure"));
      await stalePage.catch(() => undefined);
      await new Promise((resolve) => setTimeout(resolve, 0));
      await waitFor(() => {
        expect(screen.getByText("Loading more slides…")).toBeTruthy();
        expect(screen.queryByText("Stale cursor failure")).toBeNull();
        expect(
          screen.queryByRole("heading", { name: "Unclassified photo stale" }),
        ).toBeNull();
      });
      finishFresh?.({ slides: [focusSlide("fresh")], next_cursor: null });
      await waitFor(() =>
        expect(screen.queryByText("Loading more slides…")).toBeNull(),
      );
      expect(
        screen.getByRole("heading", { name: "Refreshed capture" }),
      ).toBeTruthy();
      expect(
        screen.getByRole("textbox", { name: "AI note optional" }),
      ).toHaveProperty("value", "Retained note");
      await fireEvent.click(
        screen.getByRole("button", { name: "Next record" }),
      );
      expect(
        await screen.findByRole("heading", {
          name: "Unclassified photo fresh",
        }),
      ).toBeTruthy();
      expect(
        apiMock.mock.calls.filter(
          ([path]) =>
            path === "/review/focus?filter=later&limit=20&cursor=fresh",
        ),
      ).toHaveLength(1);
    },
  );

  it("keeps a newer Next action busy when a superseded traversal finishes", async () => {
    let finishStale: ((value: unknown) => void) | undefined;
    const stalePage = new Promise((resolve) => {
      finishStale = resolve;
    });
    let finishFresh: ((value: unknown) => void) | undefined;
    const freshPage = new Promise((resolve) => {
      finishFresh = resolve;
    });
    let firstPageCalls = 0;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20") {
        firstPageCalls += 1;
        return {
          slides: [focusSlide(firstPageCalls === 1 ? "one" : "refreshed")],
          next_cursor: firstPageCalls === 1 ? "stale" : "fresh",
        };
      }
      if (path === "/review/focus?filter=later&limit=20&cursor=stale")
        return stalePage;
      if (path === "/review/focus?filter=later&limit=20&cursor=fresh")
        return freshPage;
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);
    await showFocusReview();
    await screen.findByRole("heading", { name: "Unclassified photo one" });
    await fireEvent.click(screen.getByRole("button", { name: "Next record" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/review/focus?filter=later&limit=20&cursor=stale",
      ),
    );
    await fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await screen.findByRole("heading", {
      name: "Unclassified photo refreshed",
    });
    await fireEvent.click(screen.getByRole("button", { name: "Next record" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/review/focus?filter=later&limit=20&cursor=fresh",
      ),
    );
    finishStale?.({ slides: [focusSlide("stale")], next_cursor: null });
    await stalePage;
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.getByRole("button", { name: "Next record" })).toHaveProperty(
      "disabled",
      true,
    );
    expect(
      screen.getByRole("button", { name: "Classify & next" }),
    ).toHaveProperty("disabled", true);
    finishFresh?.({ slides: [focusSlide("fresh")], next_cursor: null });
    expect(
      await screen.findByRole("heading", { name: "Unclassified photo fresh" }),
    ).toBeTruthy();
  });

  it("stops a repeated opaque cursor after duplicate-only and empty pages without losing the current draft", async () => {
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20")
        return { slides: [focusSlide("one")], next_cursor: "a" };
      if (path === "/review/focus?filter=later&limit=20&cursor=a")
        return {
          slides: [focusSlide("one", { node_title: "Duplicate replacement" })],
          next_cursor: "b",
        };
      if (path === "/review/focus?filter=later&limit=20&cursor=b")
        return { slides: [], next_cursor: "a" };
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);
    await showFocusReview();
    await screen.findByRole("heading", { name: "Unclassified photo one" });
    await fireEvent.input(
      screen.getByRole("textbox", { name: "AI note optional" }),
      { target: { value: "Keep through duplicates" } },
    );
    await fireEvent.click(screen.getByRole("button", { name: "Next record" }));
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Next record" }),
      ).toHaveProperty("disabled", false),
    );
    for (const cursor of ["a", "b"]) {
      expect(
        apiMock.mock.calls.filter(
          ([path]) =>
            path === `/review/focus?filter=later&limit=20&cursor=${cursor}`,
        ),
      ).toHaveLength(1);
    }
    expect(
      screen.getByRole("heading", { name: "Unclassified photo one" }),
    ).toBeTruthy();
    expect(screen.queryByText("Duplicate replacement")).toBeNull();
    expect(
      screen.getByRole("textbox", { name: "AI note optional" }),
    ).toHaveProperty("value", "Keep through duplicates");
  });

  it("does not continue cursor traversal after unmount or alter a newly mounted queue", async () => {
    let finishPage: ((value: unknown) => void) | undefined;
    const pendingPage = new Promise((resolve) => {
      finishPage = resolve;
    });
    let firstPageCalls = 0;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20") {
        firstPageCalls += 1;
        return {
          slides: [focusSlide(firstPageCalls === 1 ? "one" : "new-instance")],
          next_cursor: firstPageCalls === 1 ? "pending" : null,
        };
      }
      if (path === "/review/focus?filter=later&limit=20&cursor=pending")
        return pendingPage;
      if (path === "/review/focus?filter=later&limit=20&cursor=after-unmount")
        return { slides: [focusSlide("stale")], next_cursor: null };
      throw new Error(`Unexpected API request: ${path}`);
    });
    const oldRoute = render(ReviewPage);
    await showFocusReview();
    await screen.findByRole("heading", { name: "Unclassified photo one" });
    await fireEvent.click(screen.getByRole("button", { name: "Next record" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/review/focus?filter=later&limit=20&cursor=pending",
      ),
    );
    oldRoute.unmount();
    render(ReviewPage);
    await screen.findByRole("heading", {
      name: "Unclassified photo new-instance",
    });
    finishPage?.({ slides: [], next_cursor: "after-unmount" });
    await pendingPage;
    await new Promise((resolve) => setTimeout(resolve, 0));
    await waitFor(() =>
      expect(
        screen.getByRole("heading", {
          name: "Unclassified photo new-instance",
        }),
      ).toBeTruthy(),
    );
    expect(apiMock).not.toHaveBeenCalledWith(
      "/review/focus?filter=later&limit=20&cursor=after-unmount",
    );
  });

  it("opens direct manual title editing lazily, keeps E out of native controls, and gives Escape to the field first", async () => {
    focusSlides = [focusSlide("one")];
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20")
        return { slides: focusSlides, next_cursor: null };
      if (path === "/nodes/node-one") return nodeDetail("one");
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showFocusReview();
    expect(
      apiMock.mock.calls.filter(([path]) => String(path).startsWith("/nodes/")),
    ).toHaveLength(0);
    await fireEvent.keyDown(window, { key: "e" });
    const title = await screen.findByRole("textbox", { name: "Title" });
    expect(apiMock).toHaveBeenCalledWith("/nodes/node-one");
    await fireEvent.keyDown(title, { key: "e" });
    expect(screen.getByRole("textbox", { name: "Title" })).toBeTruthy();
    await fireEvent.keyDown(title, { key: "Escape" });
    expect(
      screen.getByRole("button", {
        name: "Edit title: Unclassified photo one",
      }),
    ).toBeTruthy();
    await fireEvent.keyDown(window, { key: "Escape" });
    expect(
      await screen.findByRole("button", { name: "Suggestions" }),
    ).toBeTruthy();
  });

  it("patches only changed canonical fields and chains the returned version", async () => {
    focusSlides = [focusSlide("one")];
    const patches: Array<Record<string, unknown>> = [];
    apiMock.mockImplementation(
      async (path: string, options?: { json?: Record<string, unknown> }) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/nodes/node-one" && !options)
          return nodeDetail("one", { version: 5 });
        if (path === "/nodes/node-one" && options?.json) {
          patches.push(options.json);
          if (patches.length === 1) {
            return nodeDetail("one", {
              provisional_name: "Desk printer",
              version: 6,
            });
          }
          return nodeDetail("one", {
            provisional_name: "Desk printer",
            description: "Thermal Bluetooth printer",
            version: 7,
          });
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(
      screen.getByRole("button", {
        name: "Edit title: Unclassified photo one",
      }),
    );
    await fireEvent.input(
      await screen.findByRole("textbox", { name: "Title" }),
      { target: { value: "Desk printer" } },
    );
    await fireEvent.keyDown(screen.getByRole("textbox", { name: "Title" }), {
      key: "Enter",
    });
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toEqual({
      operation_id: "test-operation",
      expected_version: 5,
      provisional_name: "Desk printer",
    });

    const editDescription = screen.getByRole("button", {
      name: "Edit current description: A bounded current description",
    }) as HTMLButtonElement;
    await waitFor(() => expect(editDescription.disabled).toBe(false));
    await fireEvent.click(editDescription);
    const description = await screen.findByRole("textbox", {
      name: "Description",
    });
    await fireEvent.input(description, {
      target: { value: "Thermal Bluetooth printer" },
    });
    await fireEvent.keyDown(description, { key: "Enter", ctrlKey: true });
    await waitFor(() => expect(patches).toHaveLength(2));
    expect(patches[1]).toEqual({
      operation_id: "test-operation",
      expected_version: 6,
      description: "Thermal Bluetooth printer",
    });
    expect(screen.getByText("Thermal Bluetooth printer")).toBeTruthy();
  });

  it("retains direct-edit drafts per slide across Focus navigation", async () => {
    focusSlides = [focusSlide("one"), focusSlide("two")];
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20")
        return { slides: focusSlides, next_cursor: null };
      if (path === "/nodes/node-one") return nodeDetail("one");
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(
      screen.getByRole("button", {
        name: "Edit title: Unclassified photo one",
      }),
    );
    await fireEvent.input(
      await screen.findByRole("textbox", { name: "Title" }),
      { target: { value: "One unsaved draft" } },
    );
    await fireEvent.click(screen.getByRole("button", { name: "Next record" }));
    expect(
      await screen.findByRole("heading", { name: "Unclassified photo two" }),
    ).toBeTruthy();
    await fireEvent.click(
      screen.getByRole("button", { name: "Previous record" }),
    );
    expect(
      (
        (await screen.findByRole("textbox", {
          name: "Title",
        })) as HTMLInputElement
      ).value,
    ).toBe("One unsaved draft");
  });

  it("retains a conflicted title draft, reloads the detail, and retries only against the refreshed version", async () => {
    focusSlides = [focusSlide("one")];
    let getCount = 0;
    const expectedVersions: number[] = [];
    apiMock.mockImplementation(
      async (path: string, options?: { json?: Record<string, unknown> }) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/nodes/node-one" && !options) {
          getCount += 1;
          return nodeDetail("one", {
            provisional_name: getCount === 1 ? "Before" : "Server title",
            version: getCount === 1 ? 1 : 9,
          });
        }
        if (path === "/nodes/node-one" && options?.json) {
          expectedVersions.push(Number(options.json.expected_version));
          if (expectedVersions.length === 1)
            throw new ApiErrorMock("Changed", 409, {});
          return nodeDetail("one", {
            provisional_name: "My title",
            version: 10,
          });
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(
      screen.getByRole("button", {
        name: "Edit title: Unclassified photo one",
      }),
    );
    await fireEvent.input(
      await screen.findByRole("textbox", { name: "Title" }),
      { target: { value: "My title" } },
    );
    await fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/changed on the server/i)).toBeTruthy();
    expect(
      (screen.getByRole("textbox", { name: "Title" }) as HTMLInputElement)
        .value,
    ).toBe("My title");
    const retryTitle = screen.getByRole("button", {
      name: "Retry title",
    }) as HTMLButtonElement;
    await waitFor(() => expect(retryTitle.disabled).toBe(false));
    await fireEvent.click(retryTitle);
    await waitFor(() => expect(expectedVersions).toEqual([1, 9]));
  });

  it("starts a new canonical edit operation when a retryable draft changes", async () => {
    focusSlides = [focusSlide("one")];
    newUuidMock
      .mockReturnValueOnce("title-operation-one")
      .mockReturnValueOnce("title-operation-two");
    const patches: Array<Record<string, unknown>> = [];
    apiMock.mockImplementation(
      async (path: string, options?: { json?: Record<string, unknown> }) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/nodes/node-one" && !options)
          return nodeDetail("one", { version: 4 });
        if (path === "/nodes/node-one" && options?.json) {
          patches.push(options.json);
          if (patches.length === 1)
            throw new Error("Connection lost after sending");
          return nodeDetail("one", {
            provisional_name: "Printer on desk",
            version: 5,
          });
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(
      screen.getByRole("button", {
        name: "Edit title: Unclassified photo one",
      }),
    );
    const title = await screen.findByRole("textbox", { name: "Title" });
    await fireEvent.input(title, { target: { value: "Desk printer" } });
    await fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(
      await screen.findByText(/Connection lost after sending/),
    ).toBeTruthy();
    await fireEvent.input(title, { target: { value: "Printer on desk" } });
    await fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(patches).toHaveLength(2));
    expect(patches.map((payload) => payload.operation_id)).toEqual([
      "title-operation-one",
      "title-operation-two",
    ]);
  });

  it("loads structural places lazily and replays the same placement operation after a lost response", async () => {
    focusSlides = [focusSlide("one")];
    const movePayloads: Array<Record<string, unknown>> = [];
    let moveAttempts = 0;
    apiMock.mockImplementation(
      async (path: string, options?: { json?: Record<string, unknown> }) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/nodes/node-one" && !options)
          return nodeDetail("one", { version: 4 });
        if (path === "/locations/tree?include_items=false")
          return locationTree();
        if (path === "/nodes/node-one/move") {
          moveAttempts += 1;
          movePayloads.push(options?.json ?? {});
          if (moveAttempts === 1)
            throw new Error("Connection lost after sending");
          return nodeDetail("one", { parent_id: "place-home", version: 5 });
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(
      screen.getByRole("button", { name: /Placement Loose \/ unassigned/ }),
    );
    const placement = await screen.findByRole("combobox", {
      name: "Put this item in",
    });
    await fireEvent.input(placement, { target: { value: "place-home" } });
    const retryMove = screen.getByRole("button", {
      name: "Save placement",
    }) as HTMLButtonElement;
    await waitFor(() => expect(retryMove.disabled).toBe(false));
    await fireEvent.click(retryMove);
    expect(
      await screen.findByText(/Connection lost after sending/),
    ).toBeTruthy();
    const retryCreatedMove = screen.getByRole("button", {
      name: "Save placement",
    }) as HTMLButtonElement;
    await waitFor(() => expect(retryCreatedMove.disabled).toBe(false));
    await fireEvent.click(retryCreatedMove);
    await waitFor(() => expect(movePayloads).toHaveLength(2));
    expect(movePayloads[0]).toEqual({
      operation_id: "test-operation",
      expected_version: 4,
      new_parent_id: "place-home",
    });
    expect(movePayloads[1]).toEqual(movePayloads[0]);
  });

  it("keeps Loose / unassigned selected when clearing a placed item's parent", async () => {
    focusSlides = [focusSlide("one", { parent_id: "place-home" })];
    const movePayloads: Array<Record<string, unknown>> = [];
    apiMock.mockImplementation(
      async (path: string, options?: { json?: Record<string, unknown> }) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/nodes/node-one" && !options)
          return nodeDetail("one", { parent_id: "place-home", version: 4 });
        if (path === "/locations/tree?include_items=false")
          return locationTree();
        if (path === "/nodes/node-one/move") {
          movePayloads.push(options?.json ?? {});
          return nodeDetail("one", { parent_id: null, version: 5 });
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(
      await screen.findByRole("button", { name: /Placement Home/ }),
    );
    const placement = (await screen.findByRole("combobox", {
      name: "Put this item in",
    })) as HTMLSelectElement;
    expect(placement.value).toBe("place-home");
    await fireEvent.input(placement, { target: { value: "" } });
    expect(placement.value).toBe("");
    expect(
      screen.getByRole("button", { name: /Placement Loose \/ unassigned/ }),
    ).toBeTruthy();
    await fireEvent.click(
      screen.getByRole("button", { name: "Save placement" }),
    );
    await waitFor(() => expect(movePayloads).toHaveLength(1));
    expect(movePayloads[0]).toEqual({
      operation_id: "test-operation",
      expected_version: 4,
      new_parent_id: null,
    });
  });

  it("creates a structural place once, then retains it as the retryable destination if the move fails", async () => {
    focusSlides = [focusSlide("one")];
    const calls: string[] = [];
    let moveAttempts = 0;
    apiMock.mockImplementation(
      async (path: string, options?: { json?: Record<string, unknown> }) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/nodes/node-one" && !options)
          return nodeDetail("one", { version: 3 });
        if (path === "/locations/tree?include_items=false")
          return locationTree();
        if (path === "/nodes/kinds") return [locationTree().nodes[0]!.kind];
        if (path === "/nodes") {
          calls.push("create");
          expect(options?.json).toEqual({
            id: "test-operation",
            operation_id: "test-operation",
            parent_id: null,
            kind_key: "place",
            provisional_name: "Desk drawer",
            description: null,
            properties: {},
          });
          return nodeDetail("created", {
            id: "place-created",
            provisional_name: "Desk drawer",
            record_state: "ready",
            kind: locationTree().nodes[0]!.kind,
          });
        }
        if (path === "/nodes/node-one/move") {
          calls.push("move");
          moveAttempts += 1;
          if (moveAttempts === 1) throw new Error("Move interrupted");
          return nodeDetail("one", { parent_id: "place-created", version: 4 });
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(
      screen.getByRole("button", { name: /Placement Loose \/ unassigned/ }),
    );
    await fireEvent.click(
      await screen.findByRole("button", { name: "Create a place" }),
    );
    await fireEvent.input(
      await screen.findByRole("textbox", { name: "New place name" }),
      { target: { value: "Desk drawer" } },
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Create place & move item" }),
    );
    expect(
      await screen.findByText(
        /place was created, but this record was not moved/i,
      ),
    ).toBeTruthy();
    expect(calls).toEqual(["create", "move"]);
    const retryCreatedMove = screen.getByRole("button", {
      name: "Save placement",
    }) as HTMLButtonElement;
    await waitFor(() => expect(retryCreatedMove.disabled).toBe(false));
    await fireEvent.click(retryCreatedMove);
    await waitFor(() => expect(calls).toEqual(["create", "move", "move"]));
  });

  it("does not send a follow-up move after the creating route is unmounted", async () => {
    focusSlides = [focusSlide("one")];
    const original = apiMock.getMockImplementation();
    let returnCreated!: (detail: NodeDetail) => void;
    const createdResponse = new Promise<NodeDetail>((resolve) => {
      returnCreated = resolve;
    });
    const calls: string[] = [];
    apiMock.mockImplementation(async (path: string, options?: unknown) => {
      if (path === "/nodes/node-one" && !options)
        return nodeDetail("one", { version: 3 });
      if (path === "/locations/tree?include_items=false") return locationTree();
      if (path === "/nodes/kinds") return [locationTree().nodes[0]!.kind];
      if (path === "/nodes") {
        calls.push("create");
        return await createdResponse;
      }
      if (path === "/nodes/node-one/move") {
        calls.push("move");
        return nodeDetail("one", { parent_id: "place-created", version: 4 });
      }
      return original?.(path, options);
    });
    const view = render(ReviewPage);
    await showFocusReview();
    await fireEvent.click(
      screen.getByRole("button", { name: /Placement Loose \/ unassigned/ }),
    );
    await fireEvent.click(
      await screen.findByRole("button", { name: "Create a place" }),
    );
    await fireEvent.input(
      await screen.findByRole("textbox", { name: "New place name" }),
      { target: { value: "Desk drawer" } },
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Create place & move item" }),
    );
    await waitFor(() => expect(calls).toEqual(["create"]));
    view.unmount();
    returnCreated(
      nodeDetail("created", {
        id: "place-created",
        provisional_name: "Desk drawer",
        record_state: "ready",
        kind: locationTree().nodes[0]!.kind,
      }),
    );
    await createdResponse;
    // Drain continuations after the held create response, including the chained move.
    await new Promise<void>((resolve) => setTimeout(resolve, 0));
    expect(calls).toEqual(["create"]);
  });

  it("starts a new create-place operation when an uncertain draft payload changes", async () => {
    focusSlides = [focusSlide("one")];
    newUuidMock
      .mockReturnValueOnce("place-node-one")
      .mockReturnValueOnce("place-operation-one")
      .mockReturnValueOnce("place-node-two")
      .mockReturnValueOnce("place-operation-two")
      .mockReturnValue("move-operation");
    const creates: Array<{
      headers?: Record<string, string>;
      json?: Record<string, unknown>;
    }> = [];
    apiMock.mockImplementation(
      async (
        path: string,
        options?: {
          headers?: Record<string, string>;
          json?: Record<string, unknown>;
        },
      ) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/nodes/node-one" && !options)
          return nodeDetail("one", { version: 3 });
        if (path === "/locations/tree?include_items=false")
          return locationTree();
        if (path === "/nodes/kinds") return [locationTree().nodes[0]!.kind];
        if (path === "/nodes") {
          creates.push(options ?? {});
          if (creates.length === 1)
            throw new Error("Connection lost after create");
          return nodeDetail("created", {
            id: "place-created",
            provisional_name: "Office drawer",
            record_state: "ready",
            kind: locationTree().nodes[0]!.kind,
          });
        }
        if (path === "/nodes/node-one/move") {
          return nodeDetail("one", { parent_id: "place-created", version: 4 });
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(
      screen.getByRole("button", { name: /Placement Loose \/ unassigned/ }),
    );
    await fireEvent.click(
      await screen.findByRole("button", { name: "Create a place" }),
    );
    const placeName = await screen.findByRole("textbox", {
      name: "New place name",
    });
    await fireEvent.input(placeName, { target: { value: "Desk drawer" } });
    await fireEvent.click(
      screen.getByRole("button", { name: "Create place & move item" }),
    );
    expect(
      await screen.findByText(/Connection lost after create/),
    ).toBeTruthy();
    await fireEvent.input(placeName, { target: { value: "Office drawer" } });
    await fireEvent.click(
      screen.getByRole("button", { name: "Create place & move item" }),
    );

    await waitFor(() => expect(creates).toHaveLength(2));
    expect(creates.map((request) => request.json?.id)).toEqual([
      "place-node-one",
      "place-node-two",
    ]);
    expect(creates.map((request) => request.json?.operation_id)).toEqual([
      "place-operation-one",
      "place-operation-two",
    ]);
    expect(
      creates.map((request) => request.headers?.["Idempotency-Key"]),
    ).toEqual(["place-operation-one", "place-operation-two"]);
  });

  it("fails closed for an archived detail and does not mutate view-only slides", async () => {
    focusSlides = [focusSlide("one")];
    let focusLoads = 0;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20") {
        focusLoads += 1;
        return { slides: focusSlides, next_cursor: null };
      }
      if (path === "/nodes/node-one")
        return nodeDetail("one", { archived_at: "2026-08-13T12:00:00Z" });
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showFocusReview();
    expect(
      apiMock.mock.calls.filter(([path]) => String(path).startsWith("/nodes/")),
    ).toHaveLength(0);
    await fireEvent.click(
      screen.getByRole("button", {
        name: "Edit title: Unclassified photo one",
      }),
    );
    await waitFor(() => expect(focusLoads).toBe(2));
    expect(screen.queryByRole("textbox", { name: "Title" })).toBeNull();
    expect(
      apiMock.mock.calls.filter(([path]) => String(path) === "/nodes/node-one"),
    ).toHaveLength(1);
  });

  it("loads grouped tags lazily, adds and removes chips with one stable operation ID", async () => {
    focusSlides = [focusSlide("one")];
    newUuidMock
      .mockReturnValueOnce("add-tag-operation")
      .mockReturnValueOnce("remove-tag-operation");
    const requests: Array<{
      path: string;
      options?: {
        headers?: Record<string, string>;
        json?: Record<string, unknown>;
      };
    }> = [];
    const original = nodeDetail("one", {
      version: 4,
      tags: [
        {
          id: "tag-repair",
          name: "repair",
          source_kind: "user",
          review_state: "accepted",
        },
        {
          id: "tag-ai",
          name: "suggested",
          source_kind: "model",
          review_state: "accepted",
        },
      ],
    });
    apiMock.mockImplementation(
      async (
        path: string,
        options?: {
          headers?: Record<string, string>;
          json?: Record<string, unknown>;
        },
      ) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/nodes/node-one" && !options) return original;
        if (path === "/nodes/node-one/tags/workshop") {
          requests.push({ path, options });
          return nodeDetail("one", {
            version: 5,
            tags: [
              ...original.tags,
              {
                id: "tag-workshop",
                name: "workshop",
                source_kind: "user",
                review_state: "accepted",
              },
            ],
          });
        }
        if (path === "/nodes/node-one/tags/tag-repair") {
          requests.push({ path, options });
          return nodeDetail("one", {
            version: 6,
            tags: [
              {
                id: "tag-ai",
                name: "suggested",
                source_kind: "model",
                review_state: "accepted",
              },
              {
                id: "tag-workshop",
                name: "workshop",
                source_kind: "user",
                review_state: "accepted",
              },
            ],
          });
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showFocusReview();
    expect(
      apiMock.mock.calls.filter(([path]) => String(path) === "/nodes/node-one"),
    ).toHaveLength(0);
    await fireEvent.click(screen.getByRole("button", { name: "Edit tags" }));
    expect(await screen.findByText("repair")).toBeTruthy();
    expect(screen.getByText("suggested")).toBeTruthy();
    await fireEvent.input(screen.getByRole("textbox", { name: "Add tag" }), {
      target: { value: "workshop" },
    });
    await fireEvent.keyDown(screen.getByRole("textbox", { name: "Add tag" }), {
      key: "Enter",
    });
    await waitFor(() => expect(requests).toHaveLength(1));
    expect(requests[0]).toEqual({
      path: "/nodes/node-one/tags/workshop",
      options: {
        method: "PUT",
        headers: { "Idempotency-Key": "add-tag-operation" },
        json: { expected_version: 4, operation_id: "add-tag-operation" },
      },
    });
    const removeRepair = screen.getByRole("button", {
      name: "Remove tag repair",
    }) as HTMLButtonElement;
    await waitFor(() => expect(removeRepair.disabled).toBe(false));
    await fireEvent.click(removeRepair);
    await waitFor(() => expect(requests).toHaveLength(2));
    expect(requests[1]).toEqual({
      path: "/nodes/node-one/tags/tag-repair",
      options: {
        method: "DELETE",
        headers: { "Idempotency-Key": "remove-tag-operation" },
        json: { expected_version: 5, operation_id: "remove-tag-operation" },
      },
    });
    const tagInput = screen.getByRole("textbox", {
      name: "Add tag",
    }) as HTMLInputElement;
    await waitFor(() => expect(tagInput.disabled).toBe(false));
    await fireEvent.keyDown(tagInput, { key: "Escape" });
    expect(screen.queryByRole("textbox", { name: "Add tag" })).toBeNull();
  });

  it("keeps a tag add operation stable on an uncertain retry and starts a new one after an edit", async () => {
    focusSlides = [focusSlide("one")];
    newUuidMock
      .mockReturnValueOnce("tag-operation-one")
      .mockReturnValueOnce("tag-operation-two");
    const attempts: Array<Record<string, unknown>> = [];
    apiMock.mockImplementation(
      async (
        path: string,
        options?: {
          headers?: Record<string, string>;
          json?: Record<string, unknown>;
        },
      ) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/nodes/node-one" && !options)
          return nodeDetail("one", { version: 3 });
        if (path.startsWith("/nodes/node-one/tags/")) {
          attempts.push(options?.json ?? {});
          if (attempts.length === 1)
            throw new Error("Connection lost after tag add");
          return nodeDetail("one", {
            version: 4,
            tags: [
              {
                id: "tag-desk",
                name: "desk",
                source_kind: "user",
                review_state: "accepted",
              },
            ],
          });
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(screen.getByRole("button", { name: "Edit tags" }));
    const input = (await screen.findByRole("textbox", {
      name: "Add tag",
    })) as HTMLInputElement;
    await fireEvent.input(input, { target: { value: "desk" } });
    await fireEvent.click(screen.getByRole("button", { name: "Add tag" }));
    expect(
      await screen.findByText(/Connection lost after tag add/),
    ).toBeTruthy();
    const retryTag = screen.getByRole("button", {
      name: "Retry metadata change",
    }) as HTMLButtonElement;
    await waitFor(() => expect(retryTag.disabled).toBe(false));
    await fireEvent.click(retryTag);
    await waitFor(() => expect(attempts).toHaveLength(2));
    expect(attempts.map((payload) => payload.operation_id)).toEqual([
      "tag-operation-one",
      "tag-operation-one",
    ]);
    const addTag = screen.getByRole("button", {
      name: "Add tag",
    }) as HTMLButtonElement;
    await waitFor(() => expect(input.disabled).toBe(false));
    await fireEvent.input(input, { target: { value: "office" } });
    await waitFor(() => expect(addTag.disabled).toBe(false));
    await fireEvent.click(addTag);
    await waitFor(() => expect(attempts).toHaveLength(3));
    expect(attempts[2]?.operation_id).toBe("tag-operation-two");
  });

  it("loads definitions per kind only when properties open and serializes typed values with exact pins", async () => {
    focusSlides = [focusSlide("one")];
    newUuidMock
      .mockReturnValueOnce("number-operation")
      .mockReturnValueOnce("boolean-operation");
    const definitions = [
      attributeDefinition("weight", {
        display_name: "Weight",
        value_type: "number",
        revision: 7,
        value_schema: { minimum: 0, integer: true },
      }),
      attributeDefinition("portable", {
        display_name: "Portable",
        value_type: "boolean",
        revision: 3,
      }),
    ];
    const requests: Array<{
      path: string;
      options?: {
        headers?: Record<string, string>;
        json?: Record<string, unknown>;
      };
    }> = [];
    apiMock.mockImplementation(
      async (
        path: string,
        options?: {
          headers?: Record<string, string>;
          json?: Record<string, unknown>;
        },
      ) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/nodes/node-one" && !options)
          return nodeDetail("one", { version: 8 });
        if (path === "/metadata/attribute-definitions?kind_key=item")
          return definitions;
        if (path.startsWith("/nodes/node-one/attributes/")) {
          requests.push({ path, options });
          return nodeDetail("one", { version: requests.length === 1 ? 9 : 10 });
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showFocusReview();
    expect(
      apiMock.mock.calls.filter(([path]) =>
        String(path).startsWith("/metadata/attribute-definitions"),
      ),
    ).toHaveLength(0);
    await fireEvent.click(
      screen.getByRole("button", { name: "Edit properties" }),
    );
    expect(
      await screen.findByRole("spinbutton", { name: "Weight" }),
    ).toBeTruthy();
    expect(
      apiMock.mock.calls.filter(
        ([path]) =>
          String(path) === "/metadata/attribute-definitions?kind_key=item",
      ),
    ).toHaveLength(1);
    await fireEvent.click(screen.getByRole("button", { name: "Done" }));
    await fireEvent.click(
      screen.getByRole("button", { name: "Edit properties" }),
    );
    expect(
      await screen.findByRole("spinbutton", { name: "Weight" }),
    ).toBeTruthy();
    expect(
      apiMock.mock.calls.filter(
        ([path]) =>
          String(path) === "/metadata/attribute-definitions?kind_key=item",
      ),
    ).toHaveLength(1);
    await fireEvent.input(screen.getByRole("spinbutton", { name: "Weight" }), {
      target: { value: "12" },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Save Weight" }));
    await waitFor(() => expect(requests).toHaveLength(1));
    expect(requests[0]).toEqual({
      path: "/nodes/node-one/attributes/weight",
      options: {
        method: "PUT",
        headers: { "Idempotency-Key": "number-operation" },
        json: {
          expected_version: 8,
          expected_definition_id: "definition-weight",
          expected_definition_revision: 7,
          operation_id: "number-operation",
          value: 12,
        },
      },
    });
    await fireEvent.input(screen.getByRole("combobox", { name: "Portable" }), {
      target: { value: "true" },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Save Portable" }),
    );
    await waitFor(() => expect(requests).toHaveLength(2));
    expect(requests[1]?.options?.json).toMatchObject({
      expected_version: 9,
      expected_definition_id: "definition-portable",
      expected_definition_revision: 3,
      operation_id: "boolean-operation",
      value: true,
    });
  });

  it("fails closed when the server does not advertise revision-pinned property mutation", async () => {
    focusSlides = [focusSlide("one")];
    const definitions = [
      attributeDefinition("legacy_field", {
        display_name: "Legacy field",
        mutation_pin_supported: false,
      }),
    ];
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20")
        return { slides: focusSlides, next_cursor: null };
      if (path === "/nodes/node-one") return nodeDetail("one");
      if (path === "/metadata/attribute-definitions?kind_key=item")
        return definitions;
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(
      screen.getByRole("button", { name: "Edit properties" }),
    );

    expect(
      await screen.findByText(/does not advertise revision-pinned editing/i),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Save Legacy field" }),
    ).toBeNull();
    expect(screen.queryByRole("button", { name: "Clear" })).toBeNull();
  });

  it("clears a typed property and keeps metadata drafts isolated between Focus slides", async () => {
    focusSlides = [focusSlide("one"), focusSlide("two")];
    const definitions = [
      attributeDefinition("serial", {
        display_name: "Serial",
        value_type: "identifier",
      }),
    ];
    const requests: Array<{
      path: string;
      options?: {
        headers?: Record<string, string>;
        json?: Record<string, unknown>;
      };
    }> = [];
    apiMock.mockImplementation(
      async (
        path: string,
        options?: {
          headers?: Record<string, string>;
          json?: Record<string, unknown>;
        },
      ) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/nodes/node-one" && !options)
          return nodeDetail("one", {
            version: 2,
            attributes: [
              {
                id: "attribute-serial",
                key: "serial",
                display_name: "Serial",
                value: "A-1",
                source_kind: "user",
                confidence: null,
                review_state: "accepted",
              },
            ],
          });
        if (path === "/nodes/node-two")
          return nodeDetail("two", { version: 2 });
        if (path === "/metadata/attribute-definitions?kind_key=item")
          return definitions;
        if (path === "/nodes/node-one/attributes/serial/clear") {
          requests.push({ path, options });
          return nodeDetail("one", { version: 3 });
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(
      screen.getByRole("button", { name: "Edit properties" }),
    );
    const serial = await screen.findByRole("textbox", { name: "Serial" });
    await fireEvent.input(serial, { target: { value: "Unsaved serial" } });
    await fireEvent.click(screen.getByRole("button", { name: "Next record" }));
    await screen.findByRole("heading", { name: "Unclassified photo two" });
    await fireEvent.click(
      screen.getByRole("button", { name: "Previous record" }),
    );
    expect(
      (
        (await screen.findByRole("textbox", {
          name: "Serial",
        })) as HTMLInputElement
      ).value,
    ).toBe("Unsaved serial");
    await fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(requests).toHaveLength(1));
    expect(requests[0]?.options).toEqual({
      method: "POST",
      headers: { "Idempotency-Key": "test-operation" },
      json: {
        expected_version: 2,
        expected_definition_id: "definition-serial",
        expected_definition_revision: 1,
        operation_id: "test-operation",
      },
    });
  });

  it("refreshes a successor definition and retains a conflicted property draft until explicit retry", async () => {
    focusSlides = [focusSlide("one")];
    newUuidMock
      .mockReturnValueOnce("colour-operation-one")
      .mockReturnValueOnce("colour-operation-two");
    const initial = attributeDefinition("colour", {
      display_name: "Colour",
      revision: 1,
      id: "definition-colour-one",
    });
    const successor = attributeDefinition("colour", {
      display_name: "Colour",
      revision: 2,
      id: "definition-colour-two",
    });
    const requests: Array<Record<string, unknown>> = [];
    let nodeLoads = 0;
    let definitionLoads = 0;
    apiMock.mockImplementation(
      async (
        path: string,
        options?: {
          headers?: Record<string, string>;
          json?: Record<string, unknown>;
        },
      ) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/nodes/node-one" && !options) {
          nodeLoads += 1;
          return nodeDetail("one", { version: nodeLoads === 1 ? 2 : 9 });
        }
        if (path === "/metadata/attribute-definitions?kind_key=item") {
          definitionLoads += 1;
          return definitionLoads === 1 ? [initial] : [successor];
        }
        if (path === "/nodes/node-one/attributes/colour") {
          requests.push(options?.json ?? {});
          if (requests.length === 1)
            throw new ApiErrorMock("Definition changed", 409, {});
          return nodeDetail("one", {
            version: 10,
            attributes: [
              {
                id: "attribute-colour",
                key: "colour",
                display_name: "Colour",
                value: "purple",
                source_kind: "user",
                confidence: null,
                review_state: "accepted",
              },
            ],
          });
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.click(
      screen.getByRole("button", { name: "Edit properties" }),
    );
    await fireEvent.input(
      await screen.findByRole("textbox", { name: "Colour" }),
      { target: { value: "purple" } },
    );
    await fireEvent.click(screen.getByRole("button", { name: "Save Colour" }));
    expect(
      await screen.findByText(/definition or record changed/i),
    ).toBeTruthy();
    expect(
      (screen.getByRole("textbox", { name: "Colour" }) as HTMLInputElement)
        .value,
    ).toBe("purple");
    const retryProperty = screen.getByRole("button", {
      name: "Retry metadata change",
    }) as HTMLButtonElement;
    await waitFor(() => expect(retryProperty.disabled).toBe(false));
    await fireEvent.click(retryProperty);
    await waitFor(() => expect(requests).toHaveLength(2));
    expect(requests[0]).toMatchObject({
      expected_version: 2,
      expected_definition_id: "definition-colour-one",
      expected_definition_revision: 1,
      operation_id: "colour-operation-one",
    });
    expect(requests[1]).toMatchObject({
      expected_version: 9,
      expected_definition_id: "definition-colour-two",
      expected_definition_revision: 2,
      operation_id: "colour-operation-two",
    });
    expect(definitionLoads).toBe(2);
  });

  it("offers an eligible Later voice control, honours R only outside editors and controls, and keeps it out of other filters", async () => {
    const voice = installFocusVoiceMocks();
    focusSlides = [focusSlide("one")];
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20")
        return { slides: focusSlides, next_cursor: null };
      if (path === "/review/focus?filter=needs_review&limit=20") {
        return {
          slides: [focusSlide("review", { node_state: "needs_review" })],
          next_cursor: null,
        };
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);
    try {
      await showFocusReview();
      const record = await screen.findByRole("button", {
        name: "Record voice note",
      });
      expect(record.getAttribute("aria-keyshortcuts")).toBe("R");
      await fireEvent.keyDown(
        screen.getByRole("textbox", { name: "AI note optional" }),
        { key: "r" },
      );
      await fireEvent.keyDown(record, { key: "r" });
      expect(voice.getUserMedia).not.toHaveBeenCalled();
      await fireEvent.keyDown(window, { key: "r" });
      await waitFor(() => expect(voice.getUserMedia).toHaveBeenCalledOnce());
      expect(
        screen.getByRole("button", { name: "Stop recording" }),
      ).toBeTruthy();
      await fireEvent.keyDown(window, { key: "r" });
      expect(
        await screen.findByRole("button", { name: "Replace" }),
      ).toBeTruthy();

      await fireEvent.click(
        screen.getByRole("button", { name: "Needs review" }),
      );
      expect(
        await screen.findByRole("button", {
          name: "Needs review",
          pressed: true,
        }),
      ).toBeTruthy();
      expect(screen.queryByRole("button", { name: /voice note/i })).toBeNull();
    } finally {
      voice.restore();
    }
  });

  it("finalizes a voice draft on visibility change and keeps it with the stable slide across navigation", async () => {
    const voice = installFocusVoiceMocks();
    focusSlides = [focusSlide("one"), focusSlide("two")];
    const visibilityState = Object.getOwnPropertyDescriptor(
      document,
      "visibilityState",
    );
    render(ReviewPage);
    try {
      await showFocusReview();
      await fireEvent.click(
        await screen.findByRole("button", { name: "Record voice note" }),
      );
      Object.defineProperty(document, "visibilityState", {
        configurable: true,
        value: "hidden",
      });
      document.dispatchEvent(new Event("visibilitychange"));
      expect(
        await screen.findByRole("button", { name: "Replace" }),
      ).toBeTruthy();
      expect(voice.track.stop).toHaveBeenCalledOnce();
      await fireEvent.click(
        screen.getByRole("button", { name: "Next record" }),
      );
      expect(
        await screen.findByRole("heading", { name: "Unclassified photo two" }),
      ).toBeTruthy();
      await fireEvent.click(
        screen.getByRole("button", { name: "Previous record" }),
      );
      expect(await screen.findByLabelText("Recorded voice note")).toBeTruthy();
    } finally {
      if (visibilityState)
        Object.defineProperty(document, "visibilityState", visibilityState);
      voice.restore();
    }
  });

  it("cancels a pending microphone request when navigating, stops its late stream, and never creates a draft", async () => {
    const voice = installFocusVoiceMocks();
    let resolveStream: ((stream: MediaStream) => void) | undefined;
    const pendingStream = new Promise<MediaStream>((resolve) => {
      resolveStream = resolve;
    });
    voice.getUserMedia.mockReturnValueOnce(pendingStream);
    focusSlides = [focusSlide("one"), focusSlide("two")];
    render(ReviewPage);
    try {
      await showFocusReview();
      await fireEvent.click(
        await screen.findByRole("button", { name: "Record voice note" }),
      );
      await waitFor(() => expect(voice.getUserMedia).toHaveBeenCalledOnce());
      await fireEvent.click(
        screen.getByRole("button", { name: "Next record" }),
      );
      expect(
        await screen.findByRole("heading", { name: "Unclassified photo two" }),
      ).toBeTruthy();

      resolveStream?.({
        getTracks: () => [voice.track],
      } as unknown as MediaStream);
      await waitFor(() => expect(voice.track.stop).toHaveBeenCalledOnce());
      expect(FocusVoiceMediaRecorder.instances).toHaveLength(0);
      expect(screen.queryByLabelText("Recorded voice note")).toBeNull();
    } finally {
      voice.restore();
    }
  });

  it("disposes a pending microphone request on unmount and stops a late stream without recording", async () => {
    const voice = installFocusVoiceMocks();
    let resolveStream: ((stream: MediaStream) => void) | undefined;
    const pendingStream = new Promise<MediaStream>((resolve) => {
      resolveStream = resolve;
    });
    voice.getUserMedia.mockReturnValueOnce(pendingStream);
    focusSlides = [focusSlide("one")];
    const view = render(ReviewPage);
    try {
      await showFocusReview();
      await fireEvent.click(
        await screen.findByRole("button", { name: "Record voice note" }),
      );
      await waitFor(() => expect(voice.getUserMedia).toHaveBeenCalledOnce());
      view.unmount();

      resolveStream?.({
        getTracks: () => [voice.track],
      } as unknown as MediaStream);
      await waitFor(() => expect(voice.track.stop).toHaveBeenCalledOnce());
      expect(FocusVoiceMediaRecorder.instances).toHaveLength(0);
    } finally {
      voice.restore();
    }
  });

  it("shows a retryable voice error without retaining an empty or failed recording", async () => {
    const voice = installFocusVoiceMocks();
    focusSlides = [focusSlide("one")];
    render(ReviewPage);
    try {
      await showFocusReview();
      await fireEvent.click(
        await screen.findByRole("button", { name: "Record voice note" }),
      );
      await waitFor(() =>
        expect(FocusVoiceMediaRecorder.instances).toHaveLength(1),
      );
      FocusVoiceMediaRecorder.instances[0]?.emitError(
        new Error("Recorder unavailable"),
      );

      expect(await screen.findByText("Recorder unavailable")).toBeTruthy();
      expect(screen.queryByLabelText("Recorded voice note")).toBeNull();
      expect(voice.track.stop).toHaveBeenCalledOnce();
    } finally {
      voice.restore();
    }
  });

  it("uploads a voice draft before Process with the base emitted MIME and retains a stable upload ID", async () => {
    const voice = installFocusVoiceMocks();
    focusSlides = [focusSlide("one")];
    const calls: string[] = [];
    apiMock.mockImplementation(
      async (
        path: string,
        options?: {
          json?: unknown;
          headers?: HeadersInit;
          body?: BodyInit | null;
        },
      ) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/review/focus/evidence/uploads") {
          calls.push("prepare");
          expect(options?.json).toMatchObject({
            client_upload_id: "test-operation",
            node_id: "node-one",
            observation_id: "observation-one",
            mime_type: "audio/webm",
            expected_size: 16,
          });
          expect(
            (options?.json as { expected_sha256: string }).expected_sha256,
          ).toMatch(/^[0-9a-f]{64}$/);
          return {
            status: "pending",
            upload_url: "/api/v1/media/uploads/upload-one",
          };
        }
        if (path === "/api/v1/media/uploads/upload-one") {
          calls.push("put");
          expect(options?.headers).toEqual({ "Content-Type": "audio/webm" });
          expect(options?.body).toBeInstanceOf(Blob);
          return { status: "committed", upload_url: null };
        }
        if (path === "/nodes/node-one/process") {
          calls.push("process");
          return {
            run_id: "run-one",
            state: "runnable",
            profile_revision_id: "profile-one",
            observation_id: "observation-one",
            reused: false,
          };
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);
    try {
      await showFocusReview();
      await fireEvent.click(
        await screen.findByRole("button", { name: "Record voice note" }),
      );
      await fireEvent.click(
        screen.getByRole("button", { name: "Stop recording" }),
      );
      await screen.findByLabelText("Recorded voice note");
      await fireEvent.click(
        screen.getByRole("button", { name: "Classify & next" }),
      );
      await waitFor(() => expect(calls).toEqual(["prepare", "put", "process"]));
      expect(voice.revokeObjectUrl).toHaveBeenCalledWith("blob:focus-voice-1");
    } finally {
      voice.restore();
    }
  });

  it("skips PUT for committed voice uploads, retains failed drafts, and prevents double classification", async () => {
    const voice = installFocusVoiceMocks();
    focusSlides = [focusSlide("one")];
    let attempts = 0;
    let resolveProcess: ((value: unknown) => void) | undefined;
    const pendingProcess = new Promise((resolve) => {
      resolveProcess = resolve;
    });
    apiMock.mockImplementation(
      async (
        path: string,
        options?: { json?: { client_upload_id?: string } },
      ) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/review/focus/evidence/uploads") {
          attempts += 1;
          expect(options?.json?.client_upload_id).toBe("test-operation");
          if (attempts === 1) throw new Error("Prepare unavailable");
          return { status: "committed", upload_url: "/must-not-put" };
        }
        if (path === "/must-not-put") throw new Error("PUT should be skipped");
        if (path === "/nodes/node-one/process") return pendingProcess;
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);
    try {
      await showFocusReview();
      await fireEvent.click(
        await screen.findByRole("button", { name: "Record voice note" }),
      );
      await fireEvent.click(
        screen.getByRole("button", { name: "Stop recording" }),
      );
      await fireEvent.click(
        screen.getByRole("button", { name: "Classify & next" }),
      );
      expect(
        await screen.findByText(/Voice note kept. Prepare unavailable/),
      ).toBeTruthy();
      expect(screen.getByLabelText("Recorded voice note")).toBeTruthy();
      await fireEvent.click(
        screen.getByRole("button", { name: "Classify & next" }),
      );
      await fireEvent.click(
        screen.getByRole("button", { name: "Classify & next" }),
      );
      await waitFor(() => expect(attempts).toBe(2));
      expect(
        apiMock.mock.calls.filter(
          ([path]) => path === "/nodes/node-one/process",
        ),
      ).toHaveLength(1);
      resolveProcess?.({
        run_id: "run-one",
        state: "runnable",
        profile_revision_id: "profile-one",
        observation_id: "observation-one",
        reused: false,
      });
      await pendingProcess;
    } finally {
      voice.restore();
    }
  });

  it("processes only captured slides with the exact contract and leaves other states honest", async () => {
    focusSlides = [focusSlide("one"), focusSlide("two")];
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20")
        return { slides: focusSlides, next_cursor: null };
      if (path === "/nodes/node-one/process") {
        return {
          run_id: "run-one",
          state: "runnable",
          profile_revision_id: "profile-one",
          observation_id: "observation-one",
          reused: false,
        };
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.input(
      await screen.findByRole("textbox", { name: "AI note optional" }),
      {
        target: { value: "  This is a Bluetooth printer.  " },
      },
    );
    await fireEvent.keyDown(window, { key: "Enter" });
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/nodes/node-one/process", {
        method: "POST",
        json: {
          idempotency_key: "test-operation",
          observation_id: "observation-one",
          context_note: "This is a Bluetooth printer.",
        },
      }),
    );
    expect(
      await screen.findByRole("heading", { name: "Unclassified photo two" }),
    ).toBeTruthy();
  });

  it("allows exit while a classification request is pending without duplicating Enter", async () => {
    focusSlides = [focusSlide("one")];
    let resolveProcess: ((value: unknown) => void) | undefined;
    const pendingProcess = new Promise((resolve) => {
      resolveProcess = resolve;
    });
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path === "/review/captures?limit=20")
        return { captures: deferredCaptures };
      if (path === "/review/focus?filter=later&limit=20") {
        return { slides: focusSlides, next_cursor: null };
      }
      if (path === "/nodes/node-one/process") return pendingProcess;
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showFocusReview();
    await fireEvent.keyDown(window, { key: "Enter" });
    await fireEvent.keyDown(window, { key: "Enter" });
    await waitFor(() =>
      expect(
        apiMock.mock.calls.filter(
          ([path]) => path === "/nodes/node-one/process",
        ),
      ).toHaveLength(1),
    );
    await fireEvent.click(screen.getByRole("button", { name: "Leave Focus" }));
    expect(
      await screen.findByRole("button", { name: "Suggestions" }),
    ).toBeTruthy();

    resolveProcess?.({
      run_id: "run-one",
      state: "runnable",
      profile_revision_id: "profile-one",
      observation_id: "observation-one",
      reused: false,
    });
    await pendingProcess;
  });

  it("labels terminal runs before offering another explicit classification", async () => {
    focusSlides = [
      focusSlide("one", {
        processing_run: {
          run_id: "run-one",
          state: "failed",
          active: false,
          terminal: true,
          requested_at: "2026-08-12T10:00:00Z",
          finished_at: "2026-08-12T10:01:00Z",
        },
      }),
    ];
    render(ReviewPage);

    await showFocusReview();

    expect(
      await screen.findByText(/last classification run ended failed/i),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Classify again & next" }),
    ).toBeTruthy();
  });

  it("keeps keyboard navigation available around active runs without hijacking native activation or editors", async () => {
    focusSlides = [
      focusSlide("one", {
        processing_run: {
          run_id: "run-one",
          state: "running",
          active: true,
          terminal: false,
          requested_at: "2026-08-12T10:00:00Z",
          finished_at: null,
        },
      }),
      focusSlide("two"),
    ];
    render(ReviewPage);

    await showFocusReview();
    expect(
      await screen.findByText(/Classification is already running/),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Classify & next" }),
    ).toBeNull();
    await fireEvent.keyDown(screen.getByRole("link", { name: "Open record" }), {
      key: "ArrowRight",
    });
    expect(
      await screen.findByRole("heading", { name: "Unclassified photo two" }),
    ).toBeTruthy();
    await fireEvent.keyDown(
      screen.getByRole("button", { name: "Next record" }),
      {
        key: "ArrowLeft",
      },
    );
    expect(
      await screen.findByRole("heading", { name: "Unclassified photo one" }),
    ).toBeTruthy();
    await fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(
      await screen.findByRole("heading", { name: "Unclassified photo two" }),
    ).toBeTruthy();
    const note = screen.getByRole("textbox", { name: "AI note optional" });
    await fireEvent.keyDown(note, { key: "ArrowLeft" });
    await fireEvent.keyDown(window, { key: "ArrowLeft", isComposing: true });
    await fireEvent.keyDown(window, { key: "ArrowLeft", ctrlKey: true });
    const editable = document.createElement("div");
    editable.setAttribute("contenteditable", "true");
    document.body.append(editable);
    await fireEvent.keyDown(editable, { key: "ArrowLeft" });
    editable.remove();
    expect(
      screen.getByRole("heading", { name: "Unclassified photo two" }),
    ).toBeTruthy();
    await fireEvent.keyDown(window, { key: "n" });
    expect(document.activeElement).toBe(note);
    await fireEvent.keyDown(window, { key: "Escape" });
    expect(
      await screen.findByRole("button", { name: "Suggestions" }),
    ).toBeTruthy();
  });

  it("returns focus to the inline editor trigger when title, placement, Tags, or Properties close", async () => {
    focusSlides = [focusSlide("one")];
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/nodes/node-one" && !options) return nodeDetail("one");
        if (path === "/locations/tree?include_items=false")
          return locationTree();
        if (path === "/metadata/attribute-definitions?kind_key=item") return [];
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showFocusReview();
    const titleTrigger = screen.getByRole("button", {
      name: "Edit title: Unclassified photo one",
    });
    await fireEvent.click(titleTrigger);
    const titleInput = await screen.findByRole("textbox", { name: "Title" });
    await waitFor(() => expect(document.activeElement).toBe(titleInput));
    await fireEvent.keyDown(screen.getByRole("textbox", { name: "Title" }), {
      key: "Escape",
    });
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("button", {
          name: "Edit title: Unclassified photo one",
        }),
      ),
    );

    const placementTrigger = screen.getByRole("button", {
      name: /Placement Loose \/ unassigned/,
    });
    await fireEvent.click(placementTrigger);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Cancel" }),
    );
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: /Placement Loose \/ unassigned/ }),
      ),
    );

    const tagsTrigger = screen.getByRole("button", { name: "Edit tags" });
    await fireEvent.click(tagsTrigger);
    expect(document.activeElement).toBe(
      await screen.findByRole("textbox", { name: "Add tag" }),
    );
    await fireEvent.click(screen.getByRole("button", { name: "Done" }));
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: "Edit tags" }),
      ),
    );

    const propertiesTrigger = screen.getByRole("button", {
      name: "Edit properties",
    });
    await fireEvent.click(propertiesTrigger);
    await fireEvent.click(await screen.findByRole("button", { name: "Done" }));
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: "Edit properties" }),
      ),
    );
  });

  it("announces one atomic save result and exposes shortcut guidance without changing shortcut guards", async () => {
    focusSlides = [focusSlide("one")];
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/review?limit=200") return { proposals: reviewProposals };
        if (path === "/review/captures?limit=20")
          return { captures: deferredCaptures };
        if (path === "/review/focus?filter=later&limit=20")
          return { slides: focusSlides, next_cursor: null };
        if (path === "/nodes/node-one" && !options)
          return nodeDetail("one", { version: 4 });
        if (path === "/nodes/node-one" && options?.method === "PATCH") {
          return nodeDetail("one", {
            version: 5,
            provisional_name: "Renamed in Focus",
          });
        }
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
    render(ReviewPage);

    await showFocusReview();
    expect(
      within(document.getElementById("focus-shortcuts")!).getByText(
        "Edit the title",
      ),
    ).toBeTruthy();
    const titleTrigger = screen.getByRole("button", {
      name: "Edit title: Unclassified photo one",
    });
    expect(titleTrigger.getAttribute("aria-keyshortcuts")).toBe("E");
    // The shortcut list lives in a collapsed popover, so it is not a description.
    expect(titleTrigger.getAttribute("aria-describedby")).toBeNull();
    await fireEvent.click(titleTrigger);
    await fireEvent.input(
      await screen.findByRole("textbox", { name: "Title" }),
      {
        target: { value: "Renamed in Focus" },
      },
    );
    await fireEvent.click(screen.getByRole("button", { name: "Save" }));

    const saved = await screen.findByText("Title saved.");
    expect(saved.textContent).toBe("Title saved.");
    expect(saved.getAttribute("aria-live")).toBe("polite");
    expect(saved.getAttribute("aria-atomic")).toBe("true");
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: "Edit title: Renamed in Focus" }),
      ),
    );
  });
});

describe("correction review", () => {
  async function showCorrections(): Promise<void> {
    await fireEvent.click(screen.getByRole("button", { name: "Corrections" }));
  }

  it("keeps Corrections as a sibling queue and honours its query entry point", async () => {
    reclassifications = [reclassification("one")];
    window.history.replaceState({}, "", "/review?queue=corrections");
    render(ReviewPage);

    expect(
      await screen.findByRole("heading", { name: "Portable Power Bank" }),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Suggestions" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "To classify" })).toBeTruthy();
    expect(
      screen
        .getByRole("button", { name: "Corrections" })
        .getAttribute("aria-pressed"),
    ).toBe("true");
    expect(apiMock).toHaveBeenCalledWith(
      "/reclassifications?limit=50&state=generating&state=proposed",
    );
    expect(screen.getByLabelText("Correction candidates")).toBeTruthy();
    expect(
      screen.getByText("Not addressed · current value stays"),
    ).toBeTruthy();
    expect(document.querySelector(".correction-card")).toBeTruthy();
    const diff = screen.getByRole("table", {
      name: "Current values and proposed corrections",
    });
    expect(
      within(diff)
        .getAllByRole("columnheader")
        .map((header) => header.textContent),
    ).toEqual(["Field", "Current", "Proposed", "Status"]);
    expect(
      within(diff)
        .getAllByRole("cell")
        .filter((cell) => cell.dataset.column === "Proposed").length,
    ).toBeGreaterThan(0);
  });

  it("asks only for waiting corrections until finished ones are wanted", async () => {
    const waiting = reclassification("one");
    const finished = reclassification("two", {
      node_title: "Desk lamp",
      state: "rejected",
    });
    const original = apiMock.getMockImplementation();
    apiMock.mockImplementation(async (path: string, ...rest: unknown[]) => {
      if (path.startsWith("/reclassifications?"))
        return {
          reclassifications: path.includes("state=proposed")
            ? [waiting]
            : [finished, waiting],
        };
      return original?.(path, ...rest);
    });
    render(ReviewPage);
    await showCorrections();

    await screen.findByRole("heading", { name: "Portable Power Bank" });
    expect(screen.queryByRole("heading", { name: "Desk lamp" })).toBeNull();

    await fireEvent.click(screen.getByRole("button", { name: "All" }));
    expect(
      await screen.findByRole("heading", { name: "Desk lamp" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "All" }).getAttribute("aria-pressed"),
    ).toBe("true");
    expect(apiMock).toHaveBeenCalledWith("/reclassifications?limit=50");

    await fireEvent.click(screen.getByRole("button", { name: "Waiting" }));
    await waitFor(() =>
      expect(screen.queryByRole("heading", { name: "Desk lamp" })).toBeNull(),
    );
  });

  it("builds correction evidence links and previews from each evidence media asset", async () => {
    const proposed = reclassification("one", {
      representative_media_id: "media-representative",
      representative_media_url: "/media/media-representative",
      evidence_media: [
        {
          media_asset_id: "evidence-one",
          mime_type: "image/jpeg",
          role: "original",
          position: 0,
          content_url: "/media/stale-one",
        },
        {
          media_asset_id: "evidence-two",
          mime_type: "image/jpeg",
          role: "original",
          position: 1,
          content_url: "/media/stale-two",
        },
      ],
    });
    reclassifications = [proposed];
    render(ReviewPage);
    await showCorrections();

    const evidenceOne = await screen.findByRole("img", {
      name: "Original evidence 1",
    });
    const evidenceTwo = screen.getByRole("img", {
      name: "Original evidence 2",
    });
    expect(evidenceOne.getAttribute("src")).toBe(
      "/media/evidence-one?variant=thumbnail",
    );
    expect(evidenceTwo.getAttribute("src")).toBe(
      "/media/evidence-two?variant=thumbnail",
    );
    const linkOne = evidenceOne.closest("a");
    const linkTwo = evidenceTwo.closest("a");
    expect(linkOne?.getAttribute("href")).toBe("/media/evidence-one");
    expect(linkTwo?.getAttribute("href")).toBe("/media/evidence-two");

    await fireEvent.click(linkOne!);
    const dialog = await screen.findByRole("dialog", {
      name: "Image preview",
    });
    expect(
      within(dialog)
        .getByRole("img", { name: "Original evidence 1" })
        .getAttribute("src"),
    ).toBe("/media/evidence-one?variant=preview");
  });

  it("follows the sidebar's Review link back to Suggestions and records the chosen queue", async () => {
    reclassifications = [reclassification("one")];
    window.history.replaceState({}, "", "/review?queue=corrections");
    render(ReviewPage);
    const pressed = (name: string) =>
      screen.getByRole("button", { name }).getAttribute("aria-pressed");
    await screen.findByRole("heading", { name: "Portable Power Bank" });

    await navigateWithinReview("/review");
    await waitFor(() => expect(pressed("Suggestions")).toBe("true"));
    expect(pressed("Corrections")).toBe("false");

    await showCorrections();
    expect(new URL(window.location.href).searchParams.get("queue")).toBe(
      "corrections",
    );

    // Back to an entry whose saved URL predates the shallow queue rewrite.
    await navigateWithinReview("/review?queue=corrections", "/review");
    expect(pressed("Corrections")).toBe("true");
  });

  it("renders generating candidates as status-only and keeps their evidence bounded", async () => {
    reclassifications = [reclassification("one", { state: "generating" })];
    render(ReviewPage);

    await showCorrections();

    expect(
      await screen.findByText(
        /preparing a review candidate from the original evidence/i,
      ),
    ).toBeTruthy();
    expect(
      screen.getByRole("img", { name: "Original evidence 1" }),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Accept correction" }),
    ).toBeNull();
    expect(
      screen.queryByRole("button", { name: "Reject correction" }),
    ).toBeNull();
  });

  it("posts the agreed acceptance contract with only edited reviewer overrides", async () => {
    const proposed = reclassification("one");
    reclassifications = [proposed];
    vi.spyOn(window, "confirm").mockReturnValue(true);
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path.startsWith("/reclassifications?")) return { reclassifications };
      if (path === "/reclassifications/one/decision") {
        return { ...proposed, state: "accepted" };
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showCorrections();
    const overrides = await screen.findByLabelText(
      "Reviewer overrides for Portable Power Bank",
    );
    await fireEvent.input(
      within(overrides).getByRole("textbox", { name: "Title" }),
      {
        target: { value: "Bluetooth printer" },
      },
    );
    await fireEvent.input(
      within(overrides).getByRole("textbox", { name: /Review note/ }),
      { target: { value: "  Corrected after looking at the photo.  " } },
    );
    await fireEvent.click(
      within(overrides).getByRole("button", { name: "Accept correction" }),
    );

    expect(apiMock).toHaveBeenCalledWith("/reclassifications/one/decision", {
      method: "POST",
      json: {
        operation_id: "test-operation",
        expected_version: 1,
        decision: "accept",
        overrides: { fields: { title: "Bluetooth printer" } },
        note: "Corrected after looking at the photo.",
      },
    });
    expect(
      await screen.findByText(
        "Accepted corrections stay under All as review history.",
      ),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Accept correction" }),
    ).toBeNull();
  });

  it("posts the exact reject contract and retains all drafts after a stale conflict", async () => {
    const proposed = reclassification("one");
    reclassifications = [proposed];
    vi.spyOn(window, "confirm").mockReturnValue(true);
    let decisionAttempts = 0;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/review?limit=200") return { proposals: reviewProposals };
      if (path.startsWith("/reclassifications?")) return { reclassifications };
      if (path === "/reclassifications/one/decision") {
        decisionAttempts += 1;
        if (decisionAttempts === 1) {
          throw new ApiErrorMock("stale", 409, {});
        }
        return { ...proposed, state: "rejected" };
      }
      throw new Error(`Unexpected API request: ${path}`);
    });
    render(ReviewPage);

    await showCorrections();
    const overrides = await screen.findByLabelText(
      "Reviewer overrides for Portable Power Bank",
    );
    const title = within(overrides).getByRole("textbox", { name: "Title" });
    await fireEvent.input(title, { target: { value: "Keep this draft" } });
    await fireEvent.click(
      within(overrides).getByRole("button", { name: "Accept correction" }),
    );

    expect((await within(overrides).findByRole("alert")).textContent).toContain(
      "Your edits are still here",
    );
    expect(title).toHaveProperty("value", "Keep this draft");

    await fireEvent.click(
      within(overrides).getByRole("button", { name: "Reject correction" }),
    );
    expect(apiMock).toHaveBeenLastCalledWith(
      "/reclassifications/one/decision",
      {
        method: "POST",
        json: {
          operation_id: "test-operation",
          expected_version: 1,
          decision: "reject",
          note: null,
        },
      },
    );
  });
});

describe("review queue load failures", () => {
  it("shows a failed inbox load as an error with Retry, not as nothing to review", async () => {
    const base = apiMock.getMockImplementation()!;
    let down = true;
    apiMock.mockImplementation(async (path: string, options?: never) => {
      if (path === "/review?limit=200" && down)
        throw new Error("Server unavailable");
      return base(path, options);
    });
    reviewProposals = [proposal("proposal-first", "first-title")];
    render(ReviewPage);

    await screen.findByText("Could not load review suggestions.");
    expect(screen.queryByText("Nothing needs your attention")).toBeNull();

    down = false;
    await fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(
      await screen.findByRole("button", {
        name: "Accept first-title suggestion",
      }),
    ).toBeTruthy();
    expect(screen.queryByText("Could not load review suggestions.")).toBeNull();
  });
});
