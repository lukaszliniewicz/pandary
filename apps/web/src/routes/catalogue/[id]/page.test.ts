// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/svelte";
import { tick } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  AttributeDefinition,
  CatalogueCommand,
  CatalogueCommandReceipt,
  CatalogueCommandResult,
  Category,
  LocationNode,
  NodeDetail,
  NodeKind,
  NodeListItem,
  NodeReclassificationView,
  TranscriptHistoryEntry,
} from "$lib/api/types";
import { localToday } from "$lib/dueDates";
import CatalogueDetailPage from "./+page.svelte";
import ConfirmHost from "$lib/components/ConfirmHost.svelte";

const { apiMock, notifyMock, ApiErrorMock } = vi.hoisted(() => {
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
    apiMock: vi.fn(),
    notifyMock: vi.fn(),
    ApiErrorMock,
  };
});

vi.mock("$lib/api/client", () => ({
  api: apiMock,
  ApiError: ApiErrorMock,
  mediaUrl: (mediaId: string) => `/media/${mediaId}`,
}));

vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));

vi.mock("$app/stores", async () => {
  const { readable } = await import("svelte/store");
  return {
    page: readable({
      params: { id: "record-1" },
      url: new URL("http://test/catalogue/record-1"),
    }),
  };
});

const observationOneId = "00000000-0000-4000-8000-000000000001";

function uuidForTest(value: number): string {
  return `00000000-0000-4000-8000-${value.toString().padStart(12, "0")}`;
}

const detail: NodeDetail = {
  id: "record-1",
  parent_id: null,
  kind: {
    id: "kind-1",
    key: "thing",
    display_name: "Thing",
    icon: null,
    suggests_children: false,
    label_by_default: false,
    usually_portable: true,
    is_structural: false,
  },
  provisional_name: "Audio test",
  description: null,
  record_state: "active",
  version: 1,
  properties: {},
  representative_media_id: null,
  representative_media_source: null,
  crop_derivative_status: null,
  breadcrumb: [],
  direct_child_count: 0,
  observations: [
    {
      id: observationOneId,
      kind: "photo_and_voice",
      raw_user_text: "Blue handle, stored on the middle shelf.",
      barcode_value: null,
      captured_at: "2026-08-10T10:00:00Z",
      received_at: "2026-08-10T10:00:02Z",
      media: [
        {
          id: "image-1",
          mime_type: "image/jpeg",
          byte_size: 100,
          width: 4000,
          height: 3000,
          role: "original",
          position: 0,
          url: "/media/image-1",
        },
        {
          id: "audio-1",
          mime_type: "audio/webm",
          byte_size: 100,
          width: null,
          height: null,
          role: "original",
          position: 1,
          url: "/media/audio-1",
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
  created_at: "2026-08-10T10:00:00Z",
  updated_at: "2026-08-10T10:00:00Z",
  archived_at: null,
};

function transcriptHistoryEntry(
  overrides: Partial<TranscriptHistoryEntry> = {},
): TranscriptHistoryEntry {
  return {
    id: uuidForTest(1),
    observation_id: observationOneId,
    value: "The original recording says blue handle.",
    source_kind: "model",
    confidence: 0.92,
    review_state: "accepted",
    stage_run_id: uuidForTest(2),
    supersedes_id: null,
    is_current: true,
    created_at: "2026-08-10T10:01:00Z",
    transcript_kind: "generated",
    ...overrides,
  };
}

beforeEach(() => {
  apiMock.mockReset();
  notifyMock.mockReset();
  mockNodeDetail(detail);
});

interface NodeProcessView {
  run_id: string;
  state: string;
  profile_revision_id: string;
  observation_id: string;
  reused: boolean;
}

function reclassificationView(
  overrides: Partial<NodeReclassificationView> = {},
): NodeReclassificationView {
  return {
    id: "reclassification-1",
    node_id: "record-1",
    source_observation_id: observationOneId,
    source_processing_run_id: null,
    processing_run_id: "run-reclassification-1",
    profile_revision_id: "profile-revision-1",
    state: "generating",
    correction_note: null,
    evidence_media: [
      {
        media_asset_id: "image-1",
        mime_type: "image/jpeg",
        role: "original",
        position: 0,
      },
    ],
    baseline_node_version: 1,
    baseline_snapshot: {},
    candidate_snapshot: {},
    validation_report: {},
    failure_code: null,
    failure_detail: null,
    version: 1,
    created_at: "2026-08-12T10:00:00Z",
    updated_at: "2026-08-12T10:00:00Z",
    reused: false,
    ...overrides,
  };
}

/** Every catalogue command the page sent, in order, across its batches. */
function sentCommands(): Record<string, unknown>[] {
  return apiMock.mock.calls
    .filter(([path]) => path === "/catalogue/commands")
    .flatMap(
      ([, request]) =>
        (request.json as { commands: Record<string, unknown>[] }).commands,
    );
}

function mockNodeDetail(
  node: NodeDetail,
  processResult: NodeProcessView | Error = {
    run_id: "run-1",
    state: "runnable",
    profile_revision_id: "profile-revision-1",
    observation_id: node.observations[0]?.id ?? observationOneId,
    reused: false,
  },
  reclassificationResult:
    NodeReclassificationView | Error | undefined = undefined,
  definitions: AttributeDefinition[] = [],
  categories: Category[] = [],
  children: NodeListItem[] = [],
) {
  apiMock.mockImplementation(async (path: string) => {
    if (path === `/nodes/${node.id}/process`) {
      if (processResult instanceof Error) throw processResult;
      return processResult;
    }
    if (path === `/nodes/${node.id}/reclassifications`) {
      if (reclassificationResult instanceof Error) throw reclassificationResult;
      if (reclassificationResult) return reclassificationResult;
      throw new Error("Unexpected reclassification request");
    }
    if (path === "/reclassifications/reclassification-1") {
      if (reclassificationResult instanceof Error) throw reclassificationResult;
      if (reclassificationResult) return reclassificationResult;
      throw new Error("Unexpected reclassification refresh");
    }
    if (path === "/nodes/kinds") return [node.kind];
    if (path.startsWith("/transcription/jobs?node_id=")) return { items: [] };
    if (path === "/transcription/jobs")
      return {
        id: "asr-1",
        observation_id: observationOneId,
        media_asset_id: "audio-1",
        state: "queued",
        failure_code: null,
      };
    if (path === "/processing-profiles") return [];
    if (path === `/nodes/${node.id}/split`) {
      return {
        event_id: "split-event-1",
        operation_id: "split-operation-1",
        event_type: "split",
        source_node_ids: [node.id],
        result_node_ids: ["result-1", "result-2"],
        target_node_id: null,
      };
    }
    if (path.startsWith(`/nodes/${node.id}/contents`))
      return { nodes: children };
    if (path === "/catalogue/commands")
      return {
        operation_id: "operation-1",
        dry_run: false,
        applied: true,
        results: [],
        nodes: [],
      };
    if (path.startsWith("/nodes/")) return node;
    if (path === "/locations/tree") return { nodes: [] };
    if (path === "/collections") return [];
    if (path.startsWith("/metadata/attribute-definitions?kind_key="))
      return definitions;
    if (path === "/metadata/categories?include_legacy=false") return categories;
    throw new Error(`Unexpected API request: ${path}`);
  });
}

function capturedDetail(overrides: Partial<NodeDetail> = {}): NodeDetail {
  return { ...detail, record_state: "captured", ...overrides };
}

afterEach(() => {
  cleanup();
  document.body.style.overflow = "";
});

async function openOverviewLightbox() {
  const thumbnail = await screen.findByAltText("Evidence for this record");
  const trigger = thumbnail.closest("a");
  if (!trigger) throw new Error("Overview image trigger is missing");
  await fireEvent.click(trigger);
  return {
    trigger,
    dialog: await screen.findByRole("dialog", { name: "Image preview" }),
  };
}

describe("catalogue suggested description", () => {
  it("shows an unreviewed description on the overview, marked as a suggestion", async () => {
    mockNodeDetail({
      ...detail,
      record_state: "needs_review",
      description: null,
      display_description: "A compact bit set with a long extension.",
      display_description_suggested: true,
    });
    render(CatalogueDetailPage);

    const heading = await screen.findByRole("heading", { name: /Description/ });
    expect(within(heading).getByText("Suggested")).toBeTruthy();
    expect(
      screen.getByText("A compact bit set with a long extension."),
    ).toBeTruthy();
  });
});

describe("record contents", () => {
  it("requests and marks archived children in the Contents tab", async () => {
    const archivedChild: NodeListItem = {
      id: "archived-child",
      parent_id: detail.id,
      kind: detail.kind,
      title: "Archived box",
      record_state: "archived",
      version: 1,
      representative_media_id: null,
      created_at: "2026-08-10T10:00:00Z",
      updated_at: "2026-08-10T10:00:00Z",
    };
    mockNodeDetail(
      { ...detail, direct_child_count: 1 },
      undefined,
      undefined,
      [],
      [],
      [archivedChild],
    );
    render(CatalogueDetailPage);

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/nodes/record-1/contents?include_archived=true&limit=50&offset=0",
      ),
    );
    await fireEvent.click(
      await screen.findByRole("button", { name: "Contents · 1" }),
    );
    const link = await screen.findByRole("link", { name: /Archived box/ });
    expect(within(link).getByText("Archived")).toBeTruthy();
  });

  it("loads the contents one page at a time and keeps them on a reload", async () => {
    const all: NodeListItem[] = Array.from({ length: 103 }, (_, index) => ({
      id: `child-${index}`,
      parent_id: detail.id,
      kind: detail.kind,
      title: `Child ${index}`,
      record_state: "ready",
      version: 1,
      representative_media_id: null,
      created_at: "2026-08-10T10:00:00Z",
      updated_at: "2026-08-10T10:00:00Z",
    }));
    mockNodeDetail({ ...detail, direct_child_count: 103 });
    const base = apiMock.getMockImplementation()!;
    const requests: string[] = [];
    apiMock.mockImplementation(async (path: string, options?: unknown) => {
      if (!path.startsWith("/nodes/record-1/contents?"))
        return base(path, options);
      requests.push(path);
      const params = new URLSearchParams(path.split("?")[1]);
      const limit = Number(params.get("limit"));
      // A record added in between pushes the second page back by one row.
      const offset = Number(params.get("offset"));
      const from = Math.max(0, offset - (offset ? 1 : 0));
      return {
        nodes: all.slice(from, from + limit),
        total: 103,
        limit,
        offset,
        has_more: from + limit < 103,
      };
    });
    render(CatalogueDetailPage);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Contents · 103" }),
    );
    // Text queries stay cheap with this many rows.
    const rows = () => screen.getAllByText(/^Child \d+$/);
    expect(rows()).toHaveLength(50);
    expect(screen.getByText("Showing 50 of 103")).toBeTruthy();

    await fireEvent.click(screen.getByText("Show more"));
    await waitFor(() => expect(rows()).toHaveLength(99));
    await fireEvent.click(screen.getByText("Show more"));
    await waitFor(() => expect(rows()).toHaveLength(103));
    expect(requests.map((path) => path.split("&").slice(1).join("&"))).toEqual([
      "limit=50&offset=0",
      "limit=50&offset=50",
      "limit=50&offset=100",
    ]);
    expect(screen.queryByText("Show more")).toBeNull();
    // Drawing this many rows takes a while on a busy machine.
  }, 20_000);

  function contentsServer(titles: () => string[]): string[] {
    mockNodeDetail({ ...detail, direct_child_count: titles().length });
    const base = apiMock.getMockImplementation()!;
    const requests: string[] = [];
    apiMock.mockImplementation(async (path: string, options?: unknown) => {
      if (!path.startsWith("/nodes/record-1/contents?"))
        return base(path, options);
      const params = new URLSearchParams(path.split("?")[1]);
      const limit = Number(params.get("limit"));
      const offset = Number(params.get("offset"));
      requests.push(`${offset}+${limit}`);
      const all = titles();
      return {
        nodes: all.slice(offset, offset + limit).map((title) => ({
          id: title,
          parent_id: detail.id,
          kind: detail.kind,
          title,
          record_state: "ready",
          version: 1,
          representative_media_id: null,
          created_at: "2026-08-10T10:00:00Z",
          updated_at: "2026-08-10T10:00:00Z",
        })),
        total: all.length,
        limit,
        offset,
        has_more: offset + limit < all.length,
      };
    });
    return requests;
  }

  it("reads the contents again when one left between two pages", async () => {
    let titles = Array.from({ length: 70 }, (_, index) => `Child ${index}`);
    const requests = contentsServer(() => titles);
    render(CatalogueDetailPage);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Contents · 70" }),
    );
    // Child 50 moves up into the page that has already been read.
    titles = titles.slice(1);
    await fireEvent.click(screen.getByText("Show more"));
    await waitFor(() =>
      expect(screen.getAllByText(/^Child \d+$/)).toHaveLength(69),
    );
    expect(screen.getByText("Child 50")).toBeTruthy();
    expect(screen.queryByText("Child 0")).toBeNull();
    expect(requests).toEqual(["0+50", "50+50", "0+100"]);
  });

  it("returns to as many of the contents as were loaded before", async () => {
    const titles = Array.from({ length: 320 }, (_, index) => `Child ${index}`);
    const requests = contentsServer(() => titles);
    const { component } = render(CatalogueDetailPage);
    component.snapshot.restore(250);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Contents · 320" }),
    );
    expect(screen.getByText("Showing 250 of 320")).toBeTruthy();
    expect(requests).toEqual(["0+200", "200+50"]);
    expect(component.snapshot.capture()).toBe(250);
  });
});

describe("catalogue photo crop", () => {
  it("offers a crop on each photo and opens it for the record", async () => {
    mockNodeDetail(detail);
    render(CatalogueDetailPage);

    const [crop] = await screen.findAllByRole("button", {
      name: "Crop this photo",
    });
    await fireEvent.click(crop!);

    expect(
      screen.getByRole("dialog", { name: "Crop this photo" }),
    ).toBeTruthy();
  });

  it("does not offer a crop on an archived record", async () => {
    mockNodeDetail({ ...detail, archived_at: "2026-12-01T00:00:00Z" });
    render(CatalogueDetailPage);

    await screen.findAllByRole("button", { name: /cover/i });
    expect(
      screen.queryByRole("button", { name: "Crop this photo" }),
    ).toBeNull();
  });
});

describe("catalogue initial read lifetime", () => {
  it("does not start secondary reads after the page is disposed", async () => {
    let release!: (value: NodeDetail) => void;
    const pending = new Promise<NodeDetail>((resolve) => {
      release = resolve;
    });
    apiMock.mockReset();
    apiMock.mockReturnValueOnce(pending);
    const view = render(CatalogueDetailPage);
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/nodes/record-1"),
    );
    view.unmount();
    release(detail);
    await pending;
    await tick();
    expect(apiMock).toHaveBeenCalledTimes(1);
    expect(notifyMock).not.toHaveBeenCalled();
  });

  it("does not publish an initial read error after the page is disposed", async () => {
    let reject!: (reason: Error) => void;
    const pending = new Promise<NodeDetail>((_resolve, fail) => {
      reject = fail;
    });
    apiMock.mockReset();
    apiMock.mockReturnValueOnce(pending);
    const view = render(CatalogueDetailPage);
    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(1));
    view.unmount();
    reject(new Error("Obsolete record could not load"));
    await pending.catch(() => undefined);
    await tick();
    expect(notifyMock).not.toHaveBeenCalled();
  });
});

describe("catalogue evidence audio", () => {
  it("uses complete history when a correction is outside the visible capture", async () => {
    mockNodeDetail({
      ...detail,
      transcript_history_count: 2,
      transcript_history: [
        transcriptHistoryEntry({
          id: uuidForTest(10),
          value: "Original transcript",
          is_current: false,
        }),
        transcriptHistoryEntry({
          id: uuidForTest(11),
          observation_id: null,
          value: "Unmatched correction",
          supersedes_id: uuidForTest(10),
          transcript_kind: "user_correction",
        }),
      ],
    });
    render(CatalogueDetailPage);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Evidence · 2" }),
    );
    const capture = screen.getByRole("region", { name: "Transcript history" });
    expect(within(capture).getByText("Superseded")).toBeTruthy();
    const unmatched = screen.getByRole("region", {
      name: "Transcript provenance",
    });
    expect(within(unmatched).getByText("Unmatched correction")).toBeTruthy();
    expect(within(unmatched).getByText("Current")).toBeTruthy();
  });

  it("queues transcription for an existing recording from its evidence card", async () => {
    render(CatalogueDetailPage);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Evidence · 2" }),
    );
    await fireEvent.click(screen.getByRole("button", { name: "Transcribe" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/transcription/jobs",
        expect.objectContaining({
          method: "POST",
          json: {
            node_id: "record-1",
            observation_id: observationOneId,
            media_asset_id: "audio-1",
          },
        }),
      ),
    );
    expect(await screen.findByText("Transcription queued")).toBeTruthy();
  });

  it("keeps original audio, a cover action, and the captured note together in structured evidence", async () => {
    render(CatalogueDetailPage);

    const labelCard = (
      await screen.findByRole("heading", { name: "Label" })
    ).closest("section");
    expect(labelCard).toBeTruthy();
    expect(
      within(labelCard as HTMLElement)
        .getByRole("button", {
          name: "Create label",
        })
        .closest(".card-actions"),
    ).toBeTruthy();

    await fireEvent.click(
      await screen.findByRole("button", { name: "Evidence · 2" }),
    );

    const audio = screen.getByLabelText("Original audio evidence");
    expect(audio.getAttribute("src")).toBe("/media/audio-1");
    expect(audio.closest("figure")?.classList.contains("evidence-audio")).toBe(
      true,
    );
    expect(screen.getByText("Audio evidence")).toBeTruthy();
    expect(
      screen
        .getByRole("link", { name: "Open original audio" })
        .getAttribute("href"),
    ).toBe("/media/audio-1");
    expect(screen.getByRole("button", { name: "Use as cover" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Captured note" })).toBeTruthy();
    expect(
      screen.getByText("Blue handle, stored on the middle shelf."),
    ).toBeTruthy();
  });

  it("keeps the raw note and original audio distinct from generated transcripts and user corrections", async () => {
    mockNodeDetail({
      ...detail,
      transcript_history_count: 3,
      transcript_history: [
        transcriptHistoryEntry({
          id: uuidForTest(10),
          value: "Generated transcript from the original recording.",
          is_current: false,
        }),
        transcriptHistoryEntry({
          id: uuidForTest(11),
          value: "Actually, the blue handle is on the left.",
          source_kind: "user",
          confidence: null,
          supersedes_id: uuidForTest(10),
          transcript_kind: "user_correction",
        }),
        transcriptHistoryEntry({
          id: uuidForTest(12),
          value: "Rejected generated transcript.",
          review_state: "rejected",
        }),
      ],
    });
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Evidence · 2" }),
    );

    const audio = screen.getByLabelText("Original audio evidence");
    const evidenceCard = audio.closest("article.evidence-card");
    expect(evidenceCard).toBeTruthy();
    expect(
      within(evidenceCard as HTMLElement).getByRole("heading", {
        name: "Captured note",
      }),
    ).toBeTruthy();
    expect(
      within(evidenceCard as HTMLElement).getByText(
        "Blue handle, stored on the middle shelf.",
      ),
    ).toBeTruthy();
    expect(
      within(evidenceCard as HTMLElement).getAllByRole("heading", {
        name: "Generated transcript",
      }),
    ).toHaveLength(2);
    expect(
      within(evidenceCard as HTMLElement).getByRole("heading", {
        name: "User correction",
      }),
    ).toBeTruthy();
    expect(
      within(evidenceCard as HTMLElement).getByText(
        "Generated transcript from the original recording.",
      ),
    ).toBeTruthy();
    expect(
      within(evidenceCard as HTMLElement).getByText(
        "Actually, the blue handle is on the left.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Superseded")).toBeTruthy();
    expect(screen.getByText("Current")).toBeTruthy();
    expect(screen.getByText("Rejected")).toBeTruthy();
    expect(screen.getByText(/supersedes earlier transcript/)).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "User note" })).toBeNull();
  });

  it("groups transcript history beneath the source observation without repeating it for other evidence", async () => {
    const secondObservation = {
      ...detail.observations[0],
      id: uuidForTest(20),
      kind: "photo",
      raw_user_text: null,
      media: [],
    };
    mockNodeDetail({
      ...detail,
      observations: [detail.observations[0], secondObservation],
      transcript_history_count: 2,
      transcript_history: [
        transcriptHistoryEntry({ value: "Transcript for the recording." }),
        transcriptHistoryEntry({
          id: uuidForTest(21),
          observation_id: uuidForTest(20),
          value: "Transcript for the photo capture.",
        }),
      ],
    });
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Evidence · 2" }),
    );

    const firstCard = screen
      .getByRole("heading", { name: /^photo and voice$/ })
      .closest("article.evidence-card");
    const secondCard = screen
      .getByRole("heading", { name: /^photo$/ })
      .closest("article.evidence-card");
    expect(firstCard).toBeTruthy();
    expect(secondCard).toBeTruthy();
    expect(
      within(firstCard as HTMLElement).getByText(
        "Transcript for the recording.",
      ),
    ).toBeTruthy();
    expect(
      within(secondCard as HTMLElement).getByText(
        "Transcript for the photo capture.",
      ),
    ).toBeTruthy();
    expect(
      within(firstCard as HTMLElement).queryByText(
        "Transcript for the photo capture.",
      ),
    ).toBeNull();
  });

  it("keeps unmatched transcript provenance separate from the available original evidence", async () => {
    mockNodeDetail({
      ...detail,
      transcript_history_count: 1,
      transcript_history: [
        transcriptHistoryEntry({
          observation_id: uuidForTest(99),
          value: "Transcript whose source capture is unavailable.",
        }),
      ],
    });
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Evidence · 2" }),
    );

    const provenance = screen
      .getByRole("heading", { name: "Transcript provenance" })
      .closest("section");
    expect(provenance).toBeTruthy();
    expect(
      within(provenance as HTMLElement).getByText(
        "Transcript whose source capture is unavailable.",
      ),
    ).toBeTruthy();
    expect(
      within(provenance as HTMLElement).getByText(
        /original capture is not in this response/,
      ),
    ).toBeTruthy();
  });

  it("warns when the server has bounded transcript history", async () => {
    mockNodeDetail({
      ...detail,
      transcript_history_count: 42,
      transcript_history_truncated: true,
      transcript_history: [transcriptHistoryEntry()],
    });
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Evidence · 2" }),
    );

    expect(
      screen.getByRole("status").textContent?.replace(/\s+/g, " "),
    ).toContain(
      "The server returned a bounded history: showing the latest 1 of 42 transcript entries",
    );
  });

  it("renders only bounded, verified transcript provenance from a malformed payload", async () => {
    const malformedEntries: unknown[] = [
      {
        ...transcriptHistoryEntry(),
        id: "not-a-uuid",
        value: "Invalid entry ID",
      },
      {
        ...transcriptHistoryEntry({ id: uuidForTest(40) }),
        observation_id: "UPPERCASE-NOT-A-UUID",
        value: "Invalid observation ID",
      },
      {
        ...transcriptHistoryEntry({ id: uuidForTest(41) }),
        stage_run_id: "not-a-stage-run-id",
        value: "Invalid stage run ID",
      },
      {
        ...transcriptHistoryEntry({ id: uuidForTest(42) }),
        supersedes_id: "not-a-superseded-id",
        value: "Invalid supersession ID",
      },
      {
        ...transcriptHistoryEntry({ id: uuidForTest(43) }),
        value: "   ",
      },
      {
        ...transcriptHistoryEntry({ id: uuidForTest(50) }),
        value: "x".repeat(20_001),
      },
      {
        ...transcriptHistoryEntry({ id: uuidForTest(44) }),
        source_kind: "x".repeat(97),
        value: "Overlong source kind",
      },
      {
        ...transcriptHistoryEntry({ id: uuidForTest(45) }),
        review_state: "x".repeat(33),
        value: "Overlong review state",
      },
      {
        ...transcriptHistoryEntry({ id: uuidForTest(46) }),
        created_at: "not-a-date",
        value: "Invalid date",
      },
      {
        ...transcriptHistoryEntry({ id: uuidForTest(47) }),
        confidence: 1.1,
        value: "Invalid confidence",
      },
      {
        ...transcriptHistoryEntry({ id: uuidForTest(48) }),
        is_current: "yes",
        value: "Invalid current marker",
      },
      {
        ...transcriptHistoryEntry({ id: uuidForTest(49) }),
        transcript_kind: "made_up_kind",
        value: "Invalid transcript kind",
      },
    ];
    const validEntries = Array.from({ length: 21 }, (_, index) =>
      transcriptHistoryEntry({
        id: uuidForTest(100 + index),
        value: `Verified transcript ${index + 1}`,
      }),
    );
    mockNodeDetail({
      ...detail,
      transcript_history: [
        ...malformedEntries,
        transcriptHistoryEntry({
          id: uuidForTest(90),
          value: "First duplicate transcript ID",
        }),
        transcriptHistoryEntry({
          id: uuidForTest(90),
          value: "Duplicate transcript ID",
        }),
        ...validEntries,
      ],
      transcript_history_count: Number.POSITIVE_INFINITY,
      transcript_history_truncated: "not-a-boolean",
    } as unknown as NodeDetail);
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Evidence · 2" }),
    );

    expect(screen.getByText("Verified transcript 1")).toBeTruthy();
    expect(screen.queryByText("Verified transcript 21")).toBeNull();
    expect(screen.queryByText("Invalid observation ID")).toBeNull();
    expect(screen.queryByText("Invalid transcript kind")).toBeNull();
    expect(screen.queryByText("Duplicate transcript ID")).toBeNull();
    expect(document.querySelectorAll(".transcript-entry")).toHaveLength(20);
    expect(
      screen.getByRole("status").textContent?.replace(/\s+/g, " "),
    ).toContain("Transcript provenance is partial.");
  });

  it("does not add transcript sections when the record has no transcript history", async () => {
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Evidence · 2" }),
    );

    expect(screen.getByLabelText("Original audio evidence")).toBeTruthy();
    expect(
      screen.queryByRole("heading", { name: "Transcript history" }),
    ).toBeNull();
    expect(
      screen.queryByRole("heading", { name: "Transcript provenance" }),
    ).toBeNull();
  });
});

describe("catalogue manual split", () => {
  it("offers a manual split for a one-unit leaf and sends the shared split contract", async () => {
    mockNodeDetail({
      ...detail,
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
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Split into items" }),
    );
    expect(
      await screen.findByRole("heading", {
        name: "Create separate item records",
      }),
    ).toBeTruthy();
    expect(
      screen.getByText(
        /The source record becomes historical\. Every result stays linked to the original capture and its media\./,
      ),
    ).toBeTruthy();

    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/nodes/record-1/split",
        expect.objectContaining({
          method: "POST",
          json: expect.objectContaining({
            expected_version: 1,
            inherit_source_facts: false,
            parts: expect.arrayContaining([
              expect.objectContaining({ kind_key: "thing" }),
            ]),
          }),
        }),
      ),
    );
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Created 2 records; the original is now in its lineage history.",
        "positive",
      ),
    );
    const summary = screen.getByRole("region", { name: "Split completed" });
    expect(
      within(summary).getByText(/No crop preparation was requested/i),
    ).toBeTruthy();
    expect(
      within(summary)
        .getByRole("link", { name: "Open result result-1" })
        .getAttribute("href"),
    ).toBe("/catalogue/result-1");
  });

  it("uses fact inheritance only for a quantity-conserving split", async () => {
    mockNodeDetail({
      ...detail,
      attributes: [
        {
          id: "quantity-attribute",
          key: "quantity",
          display_name: "Quantity",
          value: 3,
          source_kind: "user",
          confidence: null,
          review_state: "accepted",
        },
      ],
    });
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Split 3 units" }),
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/nodes/record-1/split",
        expect.objectContaining({
          json: expect.objectContaining({
            inherit_source_facts: true,
            parts: expect.arrayContaining([
              expect.objectContaining({ quantity: 1 }),
              expect.objectContaining({ quantity: 2 }),
            ]),
          }),
        }),
      ),
    );
  });
});

describe("catalogue crop preparation status", () => {
  it("renders server status and refreshes only when explicitly asked", async () => {
    const pending = {
      state: "pending" as const,
      lineage_event_id: "lineage-1",
      source_media_id: "image-1",
      derivative_media_id: null,
      active_representative: false,
      outbox_event_id: "outbox-1",
      outbox_state: "pending" as const,
      attempts: 0,
      retry_generation: 0,
      next_attempt_at: null,
      failure_code: null,
      retryable: true,
    };
    mockNodeDetail({ ...detail, crop_derivative_status: pending });
    render(CatalogueDetailPage);

    const pendingStatus = await screen.findByLabelText(
      "Crop preparation pending",
    );
    expect(
      within(pendingStatus).getByText(
        /original image remains available while the crop is prepared/i,
      ),
    ).toBeTruthy();
    const nodeRequestsBeforeRefresh = apiMock.mock.calls.filter(
      ([path]) => path === "/nodes/record-1",
    );
    expect(nodeRequestsBeforeRefresh).toHaveLength(1);
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(
      apiMock.mock.calls.filter(([path]) => path === "/nodes/record-1"),
    ).toHaveLength(1);

    apiMock.mockImplementation(async (path: string) => {
      if (path === "/nodes/record-1") {
        return {
          ...detail,
          crop_derivative_status: {
            ...pending,
            state: "ready",
            derivative_media_id: "crop-1",
            active_representative: false,
          },
        };
      }
      throw new Error(`Unexpected status request: ${path}`);
    });

    await fireEvent.click(
      within(pendingStatus).getByRole("button", { name: "Refresh" }),
    );
    expect(await screen.findByLabelText("Cropped image ready")).toBeTruthy();
    expect(
      screen.getByRole("heading", { name: "The crop is ready to use" }),
    ).toBeTruthy();
    expect(
      apiMock.mock.calls.filter(([path]) => path === "/nodes/record-1"),
    ).toHaveLength(2);
  });
  it("does not announce a late crop refresh failure after the record is unmounted", async () => {
    const pending: NonNullable<NodeDetail["crop_derivative_status"]> = {
      state: "pending",
      lineage_event_id: "lineage-1",
      source_media_id: "image-1",
      derivative_media_id: null,
      active_representative: false,
      outbox_event_id: null,
      outbox_state: null,
      attempts: 0,
      retry_generation: 0,
      next_attempt_at: null,
      failure_code: null,
      retryable: false,
    };
    mockNodeDetail({ ...detail, crop_derivative_status: pending });
    const view = render(CatalogueDetailPage);
    const region = await screen.findByLabelText("Crop preparation pending");
    let rejectRefresh!: (error: Error) => void;
    apiMock.mockImplementation(
      () =>
        new Promise((_, reject) => {
          rejectRefresh = reject;
        }),
    );
    await fireEvent.click(
      within(region).getByRole("button", { name: "Refresh" }),
    );
    expect(
      within(region)
        .getByRole("button", { name: "Refreshing" })
        .hasAttribute("disabled"),
    ).toBe(true);
    view.unmount();
    rejectRefresh(new Error("Late status response"));
    await tick();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(notifyMock).not.toHaveBeenCalled();
  });
});

describe("catalogue photo lightbox", () => {
  it("uses saved record order across captures, deduplicates shared photos and opens the selected image", async () => {
    const first = detail.observations[0]!;
    const image = first.media[0]!;
    mockNodeDetail({
      ...detail,
      photo_order: ["image-3", "image-1", "removed", "image-3"],
      observations: [
        first,
        {
          ...first,
          id: "capture-2",
          media: [
            { ...image, id: "image-2" },
            { ...image, id: "image-3" },
            image,
          ],
        },
      ],
    });
    render(CatalogueDetailPage);
    const thumbnails = await screen.findAllByAltText(
      "Evidence for this record",
    );
    expect(thumbnails.map((img) => img.getAttribute("src"))).toEqual([
      "/media/image-3",
      "/media/image-1",
      "/media/image-2",
    ]);
    const reorder = screen.getByRole("button", { name: "Reorder photos" });
    await fireEvent.click(reorder);
    const editor = await screen.findByRole("dialog", {
      name: "Reorder photos",
    });
    expect(
      [...within(editor).getByRole("list").querySelectorAll("img")].map((img) =>
        img.getAttribute("src"),
      ),
    ).toEqual(["/media/image-3", "/media/image-1", "/media/image-2"]);
    await fireEvent.click(
      within(editor).getByRole("button", { name: "Cancel" }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await fireEvent.click(thumbnails[2]!.closest("a")!);
    const preview = await screen.findByRole("dialog", {
      name: "Image preview",
    });
    expect(
      within(preview)
        .getByRole("img", { name: "Evidence for this record" })
        .getAttribute("src"),
    ).toBe("/media/image-2");
    expect(within(preview).getByText("Evidence image 3 of 3")).toBeTruthy();
  });

  it("keeps the overview media URL as an anchor fallback and opens that image with its existing alt text", async () => {
    render(CatalogueDetailPage);

    const thumbnail = await screen.findByAltText("Evidence for this record");
    const trigger = thumbnail.closest("a");
    expect(trigger?.getAttribute("href")).toBe("/media/image-1");

    await fireEvent.click(trigger as HTMLAnchorElement);

    const dialog = await screen.findByRole("dialog", { name: "Image preview" });
    const image = within(dialog).getByRole("img", {
      name: "Evidence for this record",
    });
    expect(image.getAttribute("src")).toBe("/media/image-1");
    expect(dialog.getAttribute("aria-modal")).toBe("true");
  });

  it("moves focus into the lightbox, contains Tab, and returns focus to the overview trigger", async () => {
    render(CatalogueDetailPage);

    const { dialog, trigger } = await openOverviewLightbox();
    const close = within(dialog).getByRole("button", {
      name: "Close image preview",
    });
    await waitFor(() => expect(document.activeElement).toBe(close));

    await fireEvent.keyDown(close, { key: "Tab" });
    expect(document.activeElement).toBe(close);

    await fireEvent.click(close);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(trigger));
  });

  it("restores body scroll after the close button dismisses the lightbox", async () => {
    document.body.style.overflow = "scroll";
    render(CatalogueDetailPage);

    const { dialog } = await openOverviewLightbox();
    expect(document.body.style.overflow).toBe("hidden");

    await fireEvent.click(
      within(dialog).getByRole("button", { name: "Close image preview" }),
    );
    expect(document.body.style.overflow).toBe("scroll");
  });

  it("dismisses the lightbox from its backdrop", async () => {
    render(CatalogueDetailPage);

    const { dialog } = await openOverviewLightbox();
    const backdrop = dialog.parentElement as HTMLElement;
    // A real click on the backdrop starts with a press there too.
    await fireEvent.pointerDown(backdrop);
    await fireEvent.click(backdrop);

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("dismisses the lightbox with Escape", async () => {
    render(CatalogueDetailPage);

    const { dialog } = await openOverviewLightbox();
    await fireEvent.keyDown(
      within(dialog).getByRole("button", { name: "Close image preview" }),
      { key: "Escape" },
    );

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("opens an Evidence image in the same lightbox while preserving its original alt text", async () => {
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Evidence · 2" }),
    );
    const thumbnail = screen.getByAltText("Original evidence");
    const trigger = thumbnail.closest("a");
    expect(trigger?.getAttribute("href")).toBe("/media/image-1");
    await fireEvent.click(trigger as HTMLAnchorElement);

    const dialog = await screen.findByRole("dialog", { name: "Image preview" });
    expect(
      within(dialog)
        .getByRole("img", { name: "Original evidence" })
        .getAttribute("src"),
    ).toBe("/media/image-1");
  });

  it("keeps the Cover action separate from the lightbox trigger", async () => {
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Evidence · 2" }),
    );
    await fireEvent.click(screen.getByRole("button", { name: "Use as cover" }));

    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() =>
      expect(
        apiMock.mock.calls.some(
          ([path]) => path === "/nodes/record-1/representative-media",
        ),
      ).toBe(true),
    );
  });
});

describe("cover selection provenance", () => {
  it.each([
    [
      "automatic",
      "crop-1",
      "Chosen automatically for this record.",
      "Use original cover",
    ],
    [
      "unknown",
      "crop-1",
      "The cover’s selection history is unavailable.",
      "Use automatic cover",
    ],
    [
      "manual",
      "image-1",
      "Pinned by a user. AI and later uploads cannot replace it.",
      "Use automatic cover",
    ],
  ] as const)(
    "keeps %s selection resettable",
    async (source, id, copy, resetLabel) => {
      mockNodeDetail({
        ...detail,
        representative_media_id: id,
        representative_media_source: source,
      });
      render(CatalogueDetailPage);
      expect(await screen.findByText(copy)).toBeTruthy();
      await fireEvent.click(screen.getByRole("button", { name: resetLabel }));
      await waitFor(() =>
        expect(apiMock).toHaveBeenCalledWith(
          "/nodes/record-1/representative-media",
          expect.objectContaining({
            method: "PUT",
            json: expect.objectContaining({
              expected_version: 1,
              media_asset_id: null,
            }),
          }),
        ),
      );
    },
  );

  it("does not offer a reset for the automatic original", async () => {
    mockNodeDetail({
      ...detail,
      representative_media_id: "image-1",
      representative_media_source: "automatic",
    });
    render(CatalogueDetailPage);
    expect(
      await screen.findByText(
        "Chosen automatically from the newest original evidence.",
      ),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: /Use (automatic|original) cover/ }),
    ).toBeNull();
  });
});

describe("catalogue capture processing", () => {
  it("only offers Process for an active captured record", async () => {
    render(CatalogueDetailPage);
    await screen.findByRole("heading", { name: "Audio test" });
    expect(screen.queryByRole("button", { name: "Process" })).toBeNull();

    cleanup();
    mockNodeDetail(capturedDetail());
    render(CatalogueDetailPage);
    expect(await screen.findByRole("button", { name: "Process" })).toBeTruthy();

    cleanup();
    mockNodeDetail(capturedDetail({ archived_at: "2026-08-12T10:00:00Z" }));
    render(CatalogueDetailPage);
    await screen.findByRole("heading", { name: "Audio test" });
    expect(screen.queryByRole("button", { name: "Process" })).toBeNull();
  });

  it("preselects the only observation and sends null context without changing the record", async () => {
    const captured = capturedDetail();
    const original = structuredClone(captured);
    mockNodeDetail(captured);
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Process" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Process this capture",
    });
    expect(
      within(dialog).queryByRole("combobox", { name: "Original capture" }),
    ).toBeNull();
    expect(within(dialog).getByText("Original capture")).toBeTruthy();

    await fireEvent.click(
      within(dialog).getByRole("button", { name: "Process in background" }),
    );
    await waitFor(() =>
      expect(
        apiMock.mock.calls.some(([path]) => path === "/nodes/record-1/process"),
      ).toBe(true),
    );
    const [, options] = apiMock.mock.calls.find(
      ([path]) => path === "/nodes/record-1/process",
    ) as [string, { method: string; json: Record<string, unknown> }];
    expect(options.method).toBe("POST");
    expect(options.json).toMatchObject({
      observation_id: observationOneId,
      context_note: null,
    });
    expect(options.json.idempotency_key).toEqual(
      expect.stringMatching(
        /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i,
      ),
    );
    expect(captured).toEqual(original);
    expect(
      screen.getByRole("heading", { name: "Processing queued" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("link", { name: "Open Activity" }).getAttribute("href"),
    ).toBe("/activity");
    expect(
      screen.getByRole("link", { name: "Open Review" }).getAttribute("href"),
    ).toBe("/review");
    expect(screen.getByRole("button", { name: "Process" })).toHaveProperty(
      "disabled",
      false,
    );
  });

  it("keeps Process available after a request, clears its prior note, and allows another submission", async () => {
    const captured = capturedDetail();
    const original = structuredClone(captured);
    mockNodeDetail(captured);
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Process" }),
    );
    const firstDialog = await screen.findByRole("dialog", {
      name: "Process this capture",
    });
    await fireEvent.input(
      within(firstDialog).getByRole("textbox", {
        name: /Context for classification/,
      }),
      { target: { value: "First correction note" } },
    );
    await fireEvent.click(
      within(firstDialog).getByRole("button", {
        name: "Process in background",
      }),
    );
    await waitFor(() =>
      expect(
        apiMock.mock.calls.filter(
          ([path]) => path === "/nodes/record-1/process",
        ),
      ).toHaveLength(1),
    );

    const retry = screen.getByRole("button", { name: "Process" });
    expect(retry).toHaveProperty("disabled", false);
    await fireEvent.click(retry);
    const secondDialog = await screen.findByRole("dialog", {
      name: "Process this capture",
    });
    const secondNote = within(secondDialog).getByRole("textbox", {
      name: /Context for classification/,
    });
    expect(secondNote).toHaveProperty("value", "");
    await fireEvent.click(
      within(secondDialog).getByRole("button", {
        name: "Process in background",
      }),
    );
    await waitFor(() =>
      expect(
        apiMock.mock.calls.filter(
          ([path]) => path === "/nodes/record-1/process",
        ),
      ).toHaveLength(2),
    );
    expect(captured).toEqual(original);
  });

  it("moves focus into the processing dialog and returns it after Escape", async () => {
    mockNodeDetail(capturedDetail());
    render(CatalogueDetailPage);

    const trigger = await screen.findByRole("button", { name: "Process" });
    await fireEvent.click(trigger);
    const dialog = await screen.findByRole("dialog", {
      name: "Process this capture",
    });
    const close = within(dialog).getByRole("button", {
      name: "Close process dialog",
    });
    await waitFor(() => expect(document.activeElement).toBe(close));

    await fireEvent.keyDown(close, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(trigger));
  });

  it("requires an explicit observation choice and trims its context note", async () => {
    const secondObservation = {
      ...detail.observations[0],
      id: uuidForTest(30),
      kind: "photo",
      raw_user_text: "Printer by the desk",
      captured_at: "2026-08-11T11:00:00Z",
      media: [],
    };
    mockNodeDetail(
      capturedDetail({
        observations: [detail.observations[0], secondObservation],
      }),
    );
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Process" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Process this capture",
    });
    const source = within(dialog).getByRole("combobox", {
      name: /Original capture/,
    });
    expect(source).toHaveProperty("value", "");
    expect(
      within(dialog).getByRole("button", { name: "Process in background" }),
    ).toHaveProperty("disabled", true);

    await fireEvent.change(source, { target: { value: uuidForTest(30) } });
    await fireEvent.input(
      within(dialog).getByRole("textbox", {
        name: /Context for classification/,
      }),
      {
        target: { value: "  This is a Bluetooth printer.  " },
      },
    );
    await fireEvent.click(
      within(dialog).getByRole("button", { name: "Process in background" }),
    );

    await waitFor(() =>
      expect(
        apiMock.mock.calls.some(([path]) => path === "/nodes/record-1/process"),
      ).toBe(true),
    );
    const [, options] = apiMock.mock.calls.find(
      ([path]) => path === "/nodes/record-1/process",
    ) as [string, { json: Record<string, unknown> }];
    expect(options.json).toMatchObject({
      observation_id: uuidForTest(30),
      context_note: "This is a Bluetooth printer.",
    });
  });

  it("describes a reused 200 response as an existing background run", async () => {
    mockNodeDetail(capturedDetail(), {
      run_id: "run-existing",
      state: "running",
      profile_revision_id: "profile-revision-1",
      observation_id: observationOneId,
      reused: true,
    });
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Process" }),
    );
    await fireEvent.click(
      await screen.findByRole("button", { name: "Process in background" }),
    );

    expect(await screen.findByText("Existing run reused")).toBeTruthy();
    expect(notifyMock).toHaveBeenCalledWith(
      "Processing was already underway for this capture.",
      "positive",
    );
  });

  it("keeps the dialog and note for safe upload and setup recovery guidance", async () => {
    mockNodeDetail(
      capturedDetail(),
      new ApiErrorMock("raw provider detail", 409, {
        detail: "do not show this",
      }),
    );
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Process" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Process this capture",
    });
    const note = within(dialog).getByRole("textbox", {
      name: /Context for classification/,
    });
    await fireEvent.input(note, {
      target: { value: "Keep this correction note" },
    });
    await fireEvent.click(
      within(dialog).getByRole("button", { name: "Process in background" }),
    );

    expect((await within(dialog).findByRole("alert")).textContent).toContain(
      "still uploading or is already being processed",
    );
    expect(note).toHaveProperty("value", "Keep this correction note");
    expect(
      within(dialog).getByRole("button", { name: "Process in background" }),
    ).toHaveProperty("disabled", false);

    mockNodeDetail(
      capturedDetail(),
      new ApiErrorMock("raw setup detail", 422, { detail: "do not show this" }),
    );
    await fireEvent.click(
      within(dialog).getByRole("button", { name: "Process in background" }),
    );
    expect((await within(dialog).findByRole("alert")).textContent).toContain(
      "Choose an active processing profile here, or set a capture default in Settings",
    );
  });

  it("disables Process with an explanation when a captured record has no observations", async () => {
    mockNodeDetail(capturedDetail({ observations: [] }));
    render(CatalogueDetailPage);

    expect(
      await screen.findByRole("button", { name: "Process" }),
    ).toHaveProperty("disabled", true);
    expect(
      screen.getByText(
        "This captured record has no original capture to send for processing.",
      ),
    ).toBeTruthy();
  });
});

describe("typed searchable properties", () => {
  it("uses archetype-scoped controls, sends typed values, and clears explicitly", async () => {
    const definitions: AttributeDefinition[] = [
      {
        id: "definition-quantity",
        key: "quantity",
        revision: 1,
        display_name: "Quantity",
        value_type: "number",
        value_schema: { minimum: 1, maximum: 100, integer: true },
        facetable: true,
        searchable: true,
        display_priority: 90,
        search_weight: 1,
        applicable_kind_keys: ["thing"],
        is_system: true,
        retired_at: null,
        mutation_pin_supported: true,
      },
      {
        id: "definition-chemistry",
        key: "battery_chemistry",
        revision: 1,
        display_name: "Battery chemistry",
        value_type: "enum",
        value_schema: { enum: ["Li-ion", "NiMH"] },
        facetable: true,
        searchable: true,
        display_priority: 80,
        search_weight: 1,
        applicable_kind_keys: ["thing"],
        is_system: false,
        retired_at: null,
        mutation_pin_supported: true,
      },
      {
        id: "definition-rechargeable",
        key: "rechargeable",
        revision: 1,
        display_name: "Rechargeable",
        value_type: "boolean",
        value_schema: {},
        facetable: true,
        searchable: true,
        display_priority: 70,
        search_weight: 1,
        applicable_kind_keys: ["thing"],
        is_system: false,
        retired_at: null,
        mutation_pin_supported: true,
      },
      {
        id: "definition-dimensions",
        key: "dimensions",
        revision: 1,
        display_name: "Dimensions",
        value_type: "measurement",
        value_schema: {},
        facetable: false,
        searchable: true,
        display_priority: 60,
        search_weight: 1,
        applicable_kind_keys: ["thing"],
        is_system: true,
        retired_at: null,
        mutation_pin_supported: true,
      },
    ];
    const typedDetail: NodeDetail = {
      ...detail,
      attributes: [
        {
          id: "value-quantity",
          key: "quantity",
          display_name: "Quantity",
          value: 3,
          source_kind: "user",
          confidence: null,
          review_state: "accepted",
        },
        {
          id: "value-chemistry",
          key: "battery_chemistry",
          display_name: "Battery chemistry",
          value: "Li-ion",
          source_kind: "user",
          confidence: null,
          review_state: "accepted",
        },
        {
          id: "value-rechargeable",
          key: "rechargeable",
          display_name: "Rechargeable",
          value: true,
          source_kind: "user",
          confidence: null,
          review_state: "accepted",
        },
        {
          id: "value-dimensions",
          key: "dimensions",
          display_name: "Dimensions",
          value: { value: 14, unit: "cm" },
          source_kind: "model",
          confidence: 0.9,
          review_state: "accepted",
        },
      ],
    };
    mockNodeDetail(typedDetail, undefined, undefined, definitions);
    render(CatalogueDetailPage);

    await fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const quantity = screen.getByRole("spinbutton", { name: "Quantity" });
    expect(quantity).toHaveProperty("value", "3");
    const chemistry = screen.getByRole("combobox", {
      name: "Battery chemistry",
    });
    const rechargeable = screen.getByRole("combobox", { name: "Rechargeable" });
    expect(chemistry).toHaveProperty("value", "Li-ion");
    expect(rechargeable).toHaveProperty("value", "true");
    expect(screen.getByLabelText("Dimensions").hasAttribute("disabled")).toBe(
      true,
    );

    await fireEvent.input(quantity, { target: { value: "4" } });
    await fireEvent.change(chemistry, { target: { value: "" } });
    await fireEvent.change(rechargeable, { target: { value: "false" } });
    await fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(notifyMock).toHaveBeenCalled());
    expect(notifyMock.mock.calls.at(-1)).toEqual([
      "Record updated.",
      "positive",
    ]);

    // One atomic batch, pinned to the record version and definition revisions.
    expect(sentCommands()).toEqual([
      {
        node: "record-1",
        op: "set_property",
        key: "quantity",
        value: 4,
        unit: null,
        expected_definition_revision: 1,
        expected_version: detail.version,
      },
      { node: "record-1", op: "clear_property", key: "battery_chemistry" },
      {
        node: "record-1",
        op: "set_property",
        key: "rechargeable",
        value: false,
        unit: null,
        expected_definition_revision: 1,
      },
    ]);
    expect(apiMock).toHaveBeenCalledWith(
      "/metadata/attribute-definitions?kind_key=thing",
    );
  });
});

describe("purchase price and resale value", () => {
  function moneyDefinition(
    key: "purchase_price" | "resale_value",
  ): AttributeDefinition {
    return {
      id: `definition-${key}`,
      key,
      revision: 3,
      display_name:
        key === "purchase_price" ? "Purchase price" : "Resale value",
      value_type: "json",
      value_schema: {
        type: "object",
        required: ["amount", "currency", "basis"],
        properties: {
          amount: { type: "string" },
          currency: { type: "string" },
          basis: {
            enum: [
              "user_provided",
              "evidence",
              ...(key === "resale_value" ? ["estimate"] : []),
            ],
          },
        },
      },
      facetable: false,
      searchable: true,
      display_priority: 45,
      search_weight: 1,
      applicable_kind_keys: ["thing"],
      is_system: true,
      retired_at: null,
      mutation_pin_supported: true,
    };
  }

  it("offers normal controls and writes precise, revision-pinned prices", async () => {
    const definitions = [
      moneyDefinition("purchase_price"),
      moneyDefinition("resale_value"),
    ];
    mockNodeDetail(detail, undefined, undefined, definitions);
    render(CatalogueDetailPage);
    await fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    await fireEvent.input(screen.getByLabelText("Purchase price amount"), {
      target: { value: "249.99" },
    });
    await fireEvent.input(screen.getByLabelText("Purchase price currency"), {
      target: { value: "pln" },
    });
    await fireEvent.input(screen.getByLabelText("Resale value amount"), {
      target: { value: "120.00" },
    });
    await fireEvent.input(screen.getByLabelText("Resale value currency"), {
      target: { value: "EUR" },
    });
    await fireEvent.change(screen.getByLabelText("Resale value source basis"), {
      target: { value: "estimate" },
    });
    await fireEvent.input(screen.getByLabelText("Resale value notes"), {
      target: { value: "Approximate value in working condition." },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith("Record updated.", "positive"),
    );
    expect(sentCommands()).toEqual([
      expect.objectContaining({
        op: "set_property",
        key: "purchase_price",
        expected_definition_revision: 3,
        value: { amount: "249.99", currency: "PLN", basis: "user_provided" },
        unit: null,
      }),
      expect.objectContaining({
        op: "set_property",
        key: "resale_value",
        value: {
          amount: "120.00",
          currency: "EUR",
          basis: "estimate",
          notes: "Approximate value in working condition.",
        },
      }),
    ]);
  });

  it("rejects missing currency before any write and clears an existing value explicitly", async () => {
    const price = { amount: "0.00", currency: "PLN", basis: "user_provided" };
    const valued = {
      ...detail,
      attributes: [
        {
          id: "value-price",
          key: "purchase_price",
          display_name: "Purchase price",
          value: price,
          source_kind: "user",
          confidence: null,
          review_state: "accepted",
        },
      ],
    };
    mockNodeDetail(valued, undefined, undefined, [
      moneyDefinition("purchase_price"),
    ]);
    render(CatalogueDetailPage);
    expect(await screen.findByText("0.00 PLN · User-provided")).toBeTruthy();
    await fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    await fireEvent.input(screen.getByLabelText("Purchase price currency"), {
      target: { value: "" },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(notifyMock).toHaveBeenCalledWith(
      expect.stringContaining("currency"),
      "warning",
    );
    expect(apiMock.mock.calls.some(([, options]) => options?.method)).toBe(
      false,
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Clear Purchase price" }),
    );
    await fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(sentCommands()).toEqual([
        expect.objectContaining({
          op: "clear_property",
          key: "purchase_price",
        }),
      ]),
    );
  });
});

describe("next service", () => {
  const value = (key: string, value: unknown, unit: string | null = null) =>
    ({
      id: `value-${key}`,
      key,
      display_name: key,
      value,
      unit,
      source_kind: "user",
      confidence: null,
      review_state: "accepted",
    }) as unknown as NodeDetail["attributes"][number];

  const definitions = [
    ["service_interval", "number"],
    ["last_serviced", "date"],
  ].map(
    ([key, value_type]) =>
      ({
        id: `definition-${key}`,
        key,
        revision: 1,
        display_name: key,
        value_type,
        value_schema: {},
        retired_at: null,
      }) as unknown as AttributeDefinition,
  );
  const show = (...attributes: NodeDetail["attributes"]) =>
    mockNodeDetail(
      { ...detail, attributes },
      undefined,
      undefined,
      definitions,
    );

  it("shows the date and records a service with one press", async () => {
    show(
      value("service_interval", 1, "years"),
      value("last_serviced", "2020-02-29"),
    );
    render(CatalogueDetailPage);
    await screen.findByText(/Next service 28 February 2021/);
    await fireEvent.click(
      screen.getByRole("button", { name: "Serviced today" }),
    );
    await waitFor(() =>
      expect(sentCommands()).toEqual([
        {
          node: detail.id,
          op: "set_property",
          key: "last_serviced",
          value: localToday(),
          expected_version: detail.version,
        },
      ]),
    );
  });

  it("asks for a starting date, and stays silent without an interval", async () => {
    show(value("service_interval", 6, "months"));
    const { unmount } = render(CatalogueDetailPage);
    await screen.findByText("Add when it was last serviced to see the date.");
    unmount();
    show(value("last_serviced", "2020-02-29"));
    render(CatalogueDetailPage);
    await screen.findByText("last_serviced");
    expect(screen.queryByRole("button", { name: "Serviced today" })).toBeNull();
  });
});

describe("a loan", () => {
  const value = (key: string, content: unknown) =>
    ({
      id: `value-${key}`,
      key,
      display_name: key,
      value: content,
      source_kind: "user",
      confidence: null,
      review_state: "accepted",
    }) as NodeDetail["attributes"][number];
  const definitions = [
    {
      id: "definition-lent-to",
      key: "lent_to",
      revision: 1,
      display_name: "Lent to",
      value_type: "text",
      value_schema: {},
      applicable_kind_keys: [detail.kind.key],
      retired_at: null,
    } as unknown as AttributeDefinition,
  ];
  const show = (...attributes: NodeDetail["attributes"]) =>
    mockNodeDetail(
      { ...detail, attributes },
      undefined,
      undefined,
      definitions,
    );

  it("is offered on a record at home, and shown with a way back when out", async () => {
    show();
    const { unmount } = render(CatalogueDetailPage);
    await fireEvent.click(await screen.findByRole("button", { name: "Lend" }));
    await screen.findByRole("dialog", { name: /^Lend “/ });
    unmount();

    show(
      value("lent_to", "Anna"),
      value("lent_on", "2019-12-01"),
      value("due_back", "2020-01-01"),
    );
    render(CatalogueDetailPage);
    const borrower = await screen.findByRole("link", { name: "Anna" });
    expect(borrower.closest("p")!.textContent).toMatch(
      /Lent to\s+Anna since 1 December 2019,\s+due back 1 January 2020/,
    );
    expect(screen.queryByRole("button", { name: "Lend" })).toBeNull();
    await fireEvent.click(screen.getByRole("button", { name: "Returned" }));
    await waitFor(() =>
      expect(sentCommands()).toEqual([
        { op: "return", node: detail.id, expected_version: detail.version },
      ]),
    );
  });

  it("is not offered where the property is not in use", async () => {
    mockNodeDetail({ ...detail, attributes: [] });
    render(CatalogueDetailPage);
    await screen.findByRole("button", { name: "Edit" });
    expect(screen.queryByRole("button", { name: "Lend" })).toBeNull();
  });
});

describe("the stock of a record", () => {
  const value = (key: string, content: unknown) =>
    ({
      id: `value-${key}`,
      key,
      value: content,
      review_state: "accepted",
    }) as unknown as NodeDetail["attributes"][number];
  const definitions = ["quantity", "minimum_quantity"].map(
    (key) =>
      ({
        id: `definition-${key}`,
        key,
        revision: 1,
        display_name: key,
        value_type: "number",
        value_schema: {},
        applicable_kind_keys: [detail.kind.key],
        retired_at: null,
      }) as unknown as AttributeDefinition,
  );
  const show = (...attributes: NodeDetail["attributes"]) =>
    mockNodeDetail(
      { ...detail, attributes },
      undefined,
      undefined,
      definitions,
    );

  it("is offered, and shown with quick counts once it is kept", async () => {
    show();
    const { unmount } = render(CatalogueDetailPage);
    await fireEvent.click(await screen.findByRole("button", { name: "Stock" }));
    await screen.findByRole("dialog", { name: /^Stock of “/ });
    unmount();

    show(value("quantity", 2), value("minimum_quantity", 4));
    render(CatalogueDetailPage);
    const list = await screen.findByRole("link", { name: "Buy 2" });
    expect(list.closest("p")!.textContent).toMatch(/2 left, keep at least 4/);
    expect(screen.queryByRole("button", { name: "Stock" })).toBeNull();
    await fireEvent.click(screen.getByRole("button", { name: "Used one" }));
    await waitFor(() =>
      expect(sentCommands()).toEqual([
        { op: "change_quantity", node: detail.id, by: -1 },
      ]),
    );
  });

  it("counts a purchase once when its answer got lost and the page reloaded", async () => {
    show(value("quantity", 0), value("minimum_quantity", 6));
    const fallback = apiMock.getMockImplementation()!;
    const operations: string[] = [];
    apiMock.mockImplementation(async (path: string, ...rest: unknown[]) => {
      if (path !== "/catalogue/commands") return fallback(path, ...rest);
      operations.push(
        (rest[0] as { json: { operation_id: string } }).json.operation_id,
      );
      if (operations.length > 1)
        return { results: [{ changed: true }], nodes: [] };
      // It arrived, so the reload brings the new count and version.
      show(value("quantity", 6), value("minimum_quantity", 6));
      const reloaded = apiMock.getMockImplementation()!;
      apiMock.mockImplementation(async (next: string, ...args: unknown[]) => {
        if (next === "/catalogue/commands") {
          operations.push(
            (args[0] as { json: { operation_id: string } }).json.operation_id,
          );
          return { results: [{ changed: true }], nodes: [] };
        }
        const answer = await reloaded(next, ...args);
        return next === `/nodes/${detail.id}`
          ? { ...answer, version: detail.version + 1 }
          : answer;
      });
      throw new ApiErrorMock("No connection", 0, null);
    });
    render(CatalogueDetailPage);
    await fireEvent.click(await screen.findByRole("button", { name: "Add" }));
    const dialog = await screen.findByRole("dialog", { name: /^Add to “/ });
    const add = () =>
      fireEvent.click(within(dialog).getByRole("button", { name: "Add" }));
    await add();
    await screen.findByText(/^6 left/);
    await waitFor(() => add().then(() => expect(operations.length).toBe(2)));
    expect(operations[1]).toBe(operations[0]);
  });

  it("is not offered where the property is not in use", async () => {
    mockNodeDetail({ ...detail, attributes: [value("quantity", 2)] });
    render(CatalogueDetailPage);
    await screen.findByRole("button", { name: "Edit" });
    expect(screen.queryByRole("button", { name: "Stock" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Used one" })).toBeNull();
  });
});

describe("saving an edit", () => {
  it("sends every change in one batch and keeps the drafts when it is refused", async () => {
    mockNodeDetail(detail);
    const fallback = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string, ...rest: unknown[]) => {
      if (path === "/catalogue/commands")
        throw new Error("This record changed elsewhere");
      return fallback(path, ...rest);
    });
    render(CatalogueDetailPage);
    await fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    await fireEvent.input(screen.getByLabelText("Name"), {
      target: { value: "Renamed lamp" },
    });
    await fireEvent.input(screen.getByLabelText(/Add tags/), {
      target: { value: "desk, Desk, lighting" },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "This record changed elsewhere",
        "danger",
      ),
    );
    // Nothing applied, so the edit stays open with what the user typed.
    expect(sentCommands()).toEqual([
      {
        node: detail.id,
        op: "rename",
        name: "Renamed lamp",
        expected_version: detail.version,
      },
      { node: detail.id, op: "add_tags", tags: ["desk", "lighting"] },
    ]);
    expect(screen.getByLabelText("Name")).toHaveProperty(
      "value",
      "Renamed lamp",
    );
    expect(screen.getByLabelText(/Add tags/)).toHaveProperty(
      "value",
      "desk, Desk, lighting",
    );
  });
});

describe("governed Category assignment", () => {
  const toolsCategory: Category = {
    id: "category-tools",
    parent_id: null,
    stable_key: "tools",
    display_name: "Tools",
    full_path: ["Tools"],
    revision: 1,
    sort_order: 0,
    archived_at: null,
    origin: "user",
    governance_state: "governed",
  };

  it("assigns an existing Category by ID and renders its canonical path", async () => {
    mockNodeDetail(detail, undefined, undefined, [], [toolsCategory]);
    render(CatalogueDetailPage);
    await fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const category = screen.getByRole("combobox", { name: /Add a Category/ });
    expect(category.textContent).toContain("Tools");
    await fireEvent.change(category, { target: { value: toolsCategory.id } });
    await fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(sentCommands()).toEqual([
        {
          node: detail.id,
          op: "add_category",
          category: toolsCategory.id,
          expected_version: detail.version,
        },
      ]),
    );
    expect(
      apiMock.mock.calls.some(([path]) => path === "/metadata/taxons"),
    ).toBe(false);
  });

  it("rejects an unknown category value before mutating unrelated fields", async () => {
    mockNodeDetail(detail, undefined, undefined, [], [toolsCategory]);
    render(CatalogueDetailPage);
    await fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const category = screen.getByRole("combobox", { name: /Add a Category/ });
    const unknown = document.createElement("option");
    unknown.value = "unknown-category";
    unknown.textContent = "Unknown";
    category.append(unknown);
    await fireEvent.change(category, { target: { value: "unknown-category" } });
    await fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(notifyMock).toHaveBeenCalledWith(
      "Choose an existing governed Category from the list before saving.",
      "danger",
    );
    expect(
      apiMock.mock.calls.some(
        ([path, options]) =>
          typeof path === "string" &&
          path.startsWith("/nodes/record-1") &&
          Boolean(
            options &&
            typeof options === "object" &&
            "method" in options &&
            options.method === "PATCH",
          ),
      ),
    ).toBe(false);
  });
});

describe("virtual collection membership", () => {
  it("keeps collection editing separate from location editing", async () => {
    mockNodeDetail({
      ...detail,
      collection_membership_version: 4,
      collections: [],
    });
    render(CatalogueDetailPage);
    await fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    expect(
      await screen.findByRole("heading", { name: "Collections" }),
    ).toBeTruthy();
    expect(
      screen.getByText(/never moves the item between rooms/i),
    ).toBeTruthy();
    expect(screen.getByLabelText("Location")).toBeTruthy();
  });
});

describe("catalogue reclassification", () => {
  it("only offers Reclassify for an active ready record with original evidence", async () => {
    render(CatalogueDetailPage);
    await screen.findByRole("heading", { name: "Audio test" });
    expect(screen.queryByRole("button", { name: "Reclassify" })).toBeNull();

    cleanup();
    mockNodeDetail({ ...detail, record_state: "ready" });
    render(CatalogueDetailPage);
    expect(
      await screen.findByRole("button", { name: "Reclassify" }),
    ).toBeTruthy();

    cleanup();
    mockNodeDetail({ ...detail, record_state: "ready", observations: [] });
    render(CatalogueDetailPage);
    await screen.findByRole("heading", { name: "Audio test" });
    expect(screen.queryByRole("button", { name: "Reclassify" })).toBeNull();
  });

  it("sends an evidence-bound, trimmed correction note without mutating the live record", async () => {
    const ready = { ...detail, record_state: "ready" };
    const original = structuredClone(ready);
    mockNodeDetail(
      ready,
      undefined,
      reclassificationView({ state: "proposed" }),
    );
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Reclassify" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Reclassify this record",
    });
    expect(
      within(dialog).getByText(
        /current record remains unchanged until you explicitly accept it/i,
      ),
    ).toBeTruthy();
    const note = within(dialog).getByRole("textbox", {
      name: /What should Pandary reconsider/,
    });
    await fireEvent.input(note, {
      target: { value: "  This is a Bluetooth printer.  " },
    });
    await fireEvent.click(
      within(dialog).getByRole("button", { name: "Prepare correction" }),
    );

    await waitFor(() =>
      expect(
        apiMock.mock.calls.some(
          ([path]) => path === "/nodes/record-1/reclassifications",
        ),
      ).toBe(true),
    );
    const [, options] = apiMock.mock.calls.find(
      ([path]) => path === "/nodes/record-1/reclassifications",
    ) as [string, { method: string; json: Record<string, unknown> }];
    expect(options).toMatchObject({
      method: "POST",
      json: {
        observation_id: observationOneId,
        correction_note: "This is a Bluetooth printer.",
      },
    });
    expect(options.json.idempotency_key).toEqual(
      expect.stringMatching(
        /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i,
      ),
    );
    expect(ready).toEqual(original);
    expect(
      screen.getByRole("heading", {
        name: "Correction candidate is ready for review",
      }),
    ).toBeTruthy();
    expect(
      screen
        .getByRole("link", { name: "Review correction" })
        .getAttribute("href"),
    ).toBe("/review?queue=corrections");
  });

  it.each([
    [
      "Skonfiguruj domyślny profil",
      { detail: "Skonfiguruj domyślny profil" },
      "Skonfiguruj domyślny profil",
    ],
    [
      "The source observation is not linked to this ready record",
      { detail: { code: "source_unusable" } },
      "Choose another original capture",
    ],
  ])(
    "says why a correction was refused, whatever the language: %s",
    async (message, body, shown) => {
      mockNodeDetail(
        { ...detail, record_state: "ready" },
        undefined,
        new ApiErrorMock(message, 422, body),
      );
      render(CatalogueDetailPage);
      await fireEvent.click(
        await screen.findByRole("button", { name: "Reclassify" }),
      );
      const dialog = await screen.findByRole("dialog", {
        name: "Reclassify this record",
      });
      await fireEvent.click(
        within(dialog).getByRole("button", { name: "Prepare correction" }),
      );
      expect((await within(dialog).findByRole("alert")).textContent).toContain(
        shown,
      );
    },
  );

  it("moves focus into the correction dialog and returns it after Escape", async () => {
    mockNodeDetail({ ...detail, record_state: "ready" });
    render(CatalogueDetailPage);

    const trigger = await screen.findByRole("button", { name: "Reclassify" });
    await fireEvent.click(trigger);
    const dialog = await screen.findByRole("dialog", {
      name: "Reclassify this record",
    });
    const close = within(dialog).getByRole("button", {
      name: "Close reclassification dialog",
    });
    await waitFor(() => expect(document.activeElement).toBe(close));

    await fireEvent.keyDown(close, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(trigger));
  });

  it("keeps the correction note when the server reports a conflict", async () => {
    mockNodeDetail(
      { ...detail, record_state: "ready" },
      undefined,
      new ApiErrorMock("already generating", 409, {}),
    );
    render(CatalogueDetailPage);

    await fireEvent.click(
      await screen.findByRole("button", { name: "Reclassify" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Reclassify this record",
    });
    const note = within(dialog).getByRole("textbox", {
      name: /What should Pandary reconsider/,
    });
    await fireEvent.input(note, { target: { value: "Keep this note" } });
    await fireEvent.click(
      within(dialog).getByRole("button", { name: "Prepare correction" }),
    );

    expect((await within(dialog).findByRole("alert")).textContent).toContain(
      "already has a correction running",
    );
    expect(note).toHaveProperty("value", "Keep this note");
  });
});

describe("record organisation", () => {
  const kindOf = (
    key: string,
    display_name: string,
    container = false,
  ): NodeKind => ({
    id: `kind-${key}`,
    key,
    display_name,
    icon: null,
    suggests_children: container,
    label_by_default: false,
    usually_portable: true,
    is_structural: false,
  });
  const thing = detail.kind;
  const box = kindOf("box", "Box", true);
  const book = kindOf("book", "Book");
  const documentKind = kindOf("document", "Document");
  const activeLabel: NodeDetail["labels"][number] = {
    id: "label-1",
    token: "token-1",
    human_code: "8P7K2-MQ4S1-H",
    payload: "P1:01HXTDH368FPVB378J12MW0NMJ",
    template_revision: "standard-v1",
    marking_method: "unrecorded",
    version: 1,
    status: "active",
  };

  function receipt(
    op: CatalogueCommandResult["op"],
    code: string | null = null,
  ): CatalogueCommandReceipt {
    return {
      operation_id: "operation",
      dry_run: false,
      applied: true,
      results: [
        {
          index: 0,
          op,
          node_id: detail.id,
          changed: true,
          summary: "",
          code,
          previous_code: null,
        },
      ],
      nodes: [],
    };
  }

  type CommandBody = { operation_id: string; commands: CatalogueCommand[] };

  function mockRecord(
    initial: NodeDetail,
    options: {
      kinds?: NodeKind[];
      tree?: LocationNode[];
      command?: (
        body: CommandBody,
      ) => { receipt: CatalogueCommandReceipt; next?: NodeDetail } | Error;
      labelMarking?: () => unknown;
      /** What the server holds once the label change has been made. */
      afterLabelMarking?: NodeDetail;
    } = {},
  ) {
    let current = initial;
    apiMock.mockImplementation(
      async (
        path: string,
        request?: { method?: string; json?: Record<string, unknown> },
      ) => {
        if (path === "/catalogue/commands") {
          const outcome = options.command?.(
            request!.json as unknown as CommandBody,
          );
          if (!outcome) throw new Error("Unexpected command batch");
          if (outcome instanceof Error) throw outcome;
          if (outcome.next) current = outcome.next;
          return outcome.receipt;
        }
        if (path === "/labels/label-1/marking") {
          const result = options.labelMarking?.();
          if (options.afterLabelMarking) current = options.afterLabelMarking;
          return result;
        }
        if (path === `/nodes/${current.id}` && request?.method === "PATCH") {
          const kindKey = request.json?.kind_key;
          const kind = (options.kinds ?? []).find(
            (candidate) => candidate.key === kindKey,
          );
          current = { ...current, kind: kind ?? current.kind, version: 2 };
          return current;
        }
        if (path === "/nodes/kinds") return options.kinds ?? [current.kind];
        if (path === "/locations/tree")
          return { nodes: options.tree ?? [], roots: [] };
        if (path.startsWith("/transcription/jobs?node_id="))
          return { items: [] };
        if (path.includes("/contents")) return { nodes: [] };
        if (path.startsWith("/nodes/")) return current;
        if (path.startsWith("/metadata/attribute-definitions?kind_key="))
          return [];
        if (path === "/metadata/categories?include_legacy=false") return [];
        if (path === "/collections") return [];
        throw new Error(`Unexpected API request: ${path}`);
      },
    );
  }

  function commandBodies(): CommandBody[] {
    return apiMock.mock.calls
      .filter(([path]) => path === "/catalogue/commands")
      .map(([, request]) => request.json as CommandBody);
  }

  async function codeCard(): Promise<HTMLElement> {
    const heading = await screen.findByRole("heading", { name: "Code" });
    return heading.closest("section") as HTMLElement;
  }

  it("offers the next code or a chosen one when the record has none", async () => {
    mockRecord(detail, {
      command: () => ({
        receipt: receipt("assign_code", "4"),
        next: { ...detail, version: 2, code: "4", former_codes: [] },
      }),
    });
    render(CatalogueDetailPage);
    const card = await codeCard();
    expect(
      within(card).getByText("A short code you can write on it or say aloud."),
    ).toBeTruthy();
    expect(
      within(card).getByRole("button", { name: "Choose code" }),
    ).toBeTruthy();
    await fireEvent.click(
      within(card).getByRole("button", { name: "Assign next code" }),
    );
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith("Code 4 assigned.", "positive"),
    );
    expect(commandBodies()[0]!.commands).toEqual([
      { op: "assign_code", node: detail.id, expected_version: 1 },
    ]);
    expect(within(await codeCard()).getByText("#4")).toBeTruthy();
    expect(document.querySelector(".record-code")?.textContent).toBe("#4");
  });

  it("shows the code, its former codes and coded places in the header and label card", async () => {
    mockRecord({
      ...detail,
      code: "12",
      former_codes: ["7", "box_old"],
      labels: [activeLabel],
      breadcrumb: [
        { id: "home", name: "Home", kind_key: "place", code: "1" },
        { id: "shelf", name: "Shelf", kind_key: "shelf", code: null },
        { id: detail.id, name: "Audio test", kind_key: "thing", code: "12" },
      ],
    });
    render(CatalogueDetailPage);
    const card = await codeCard();
    expect(within(card).getByText("#12")).toBeTruthy();
    expect(within(card).getByText("Also found by: 7, box_old")).toBeTruthy();
    expect(within(card).getByRole("button", { name: "Change" })).toBeTruthy();
    expect(within(card).getByRole("button", { name: "Remove" })).toBeTruthy();
    expect(document.querySelector(".record-code")?.textContent).toBe("#12");
    expect(document.querySelector(".location")?.textContent?.trim()).toBe(
      "Home #1 / Shelf",
    );
    expect(
      screen.getByText(
        "Labels print the record code #12, with this permanent code underneath.",
      ),
    ).toBeTruthy();

    const written: string[] = [];
    const openSpy = vi.spyOn(window, "open").mockReturnValue({
      document: { write: (html: string) => written.push(html), close() {} },
    } as unknown as Window);
    try {
      const labelCard = screen
        .getByRole("heading", { name: "Label" })
        .closest("section") as HTMLElement;
      await fireEvent.click(
        within(labelCard).getByRole("button", { name: "Print" }),
      );
      expect(written[0]).toContain(
        '<h1>#12</h1><p class="permanent">8P7K2-MQ4S1-H</p>',
      );
    } finally {
      openSpy.mockRestore();
    }
  });

  it("says so when the chosen code was taken and a suffix was added", async () => {
    mockRecord(
      { ...detail, code: "12", former_codes: [] },
      {
        command: () => ({
          receipt: receipt("set_code", "spare_cables2"),
          next: {
            ...detail,
            version: 2,
            code: "spare_cables2",
            former_codes: ["12"],
          },
        }),
      },
    );
    render(CatalogueDetailPage);
    const card = await codeCard();
    await fireEvent.click(within(card).getByRole("button", { name: "Change" }));
    await fireEvent.input(within(card).getByLabelText("New code"), {
      target: { value: " spare_cables " },
    });
    await fireEvent.click(within(card).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "spare_cables was taken, so this record is spare_cables2.",
        "warning",
      ),
    );
    expect(commandBodies()[0]!.commands).toEqual([
      {
        op: "set_code",
        node: detail.id,
        code: "spare_cables",
        expected_version: 1,
      },
    ]);
    const updated = await codeCard();
    expect(within(updated).getByText("#spare_cables2")).toBeTruthy();
    expect(within(updated).getByText("Also found by: 12")).toBeTruthy();
  });

  it("keeps the editor open with the server message when a code is refused", async () => {
    mockRecord(detail, {
      command: () =>
        new ApiErrorMock(
          "Command 0 (set_code) failed: codes cannot look like a label code",
          422,
          {},
        ),
    });
    render(CatalogueDetailPage);
    const card = await codeCard();
    await fireEvent.click(
      within(card).getByRole("button", { name: "Choose code" }),
    );
    await fireEvent.input(within(card).getByLabelText("Code"), {
      target: { value: "8P7K2-MQ4S1-H" },
    });
    await fireEvent.click(within(card).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Command 0 (set_code) failed: codes cannot look like a label code",
        "danger",
      ),
    );
    expect(
      (within(card).getByLabelText("Code") as HTMLInputElement).value,
    ).toBe("8P7K2-MQ4S1-H");
  });

  it("confirms removal and explains that the old code keeps finding the record", async () => {
    mockRecord(
      { ...detail, code: "12", former_codes: [] },
      {
        command: () => ({
          receipt: receipt("clear_code"),
          next: { ...detail, version: 2, code: null, former_codes: ["12"] },
        }),
      },
    );
    render(CatalogueDetailPage);
    const card = await codeCard();
    await fireEvent.click(within(card).getByRole("button", { name: "Remove" }));
    expect(
      within(card).getByText(
        "Remove 12? Searching for 12 will still find this record.",
      ),
    ).toBeTruthy();
    expect(commandBodies()).toHaveLength(0);
    await fireEvent.click(
      within(card).getByRole("button", { name: "Remove code" }),
    );
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Code removed. 12 still finds this record.",
        "positive",
      ),
    );
    expect(commandBodies()[0]!.commands).toEqual([
      { op: "clear_code", node: detail.id, expected_version: 1 },
    ]);
    expect(
      within(await codeCard()).getByRole("button", {
        name: "Assign next code",
      }),
    ).toBeTruthy();
  });

  it("locks the container switch for container kinds and records that still hold things", async () => {
    mockRecord({
      ...detail,
      kind: box,
      holds_items: false,
      is_container: true,
    });
    const view = render(CatalogueDetailPage);
    const kindSwitch = await screen.findByRole("switch", {
      name: "Holds other things",
    });
    expect(kindSwitch.getAttribute("aria-checked")).toBe("true");
    expect(kindSwitch).toHaveProperty("disabled", true);
    expect(screen.getByText("Every Box record can hold things.")).toBeTruthy();
    view.unmount();

    mockRecord({
      ...detail,
      holds_items: true,
      is_container: true,
      direct_child_count: 2,
    });
    render(CatalogueDetailPage);
    const heldSwitch = await screen.findByRole("switch", {
      name: "Holds other things",
    });
    expect(heldSwitch.getAttribute("aria-checked")).toBe("true");
    expect(heldSwitch).toHaveProperty("disabled", true);
    expect(screen.getByText("Move its 2 records out first.")).toBeTruthy();
  });

  it("promotes a record to a container and reloads the code the server assigned", async () => {
    mockRecord(
      { ...detail, holds_items: false, is_container: false },
      {
        command: () => ({
          receipt: receipt("set_container"),
          next: {
            ...detail,
            version: 2,
            holds_items: true,
            is_container: true,
            code: "container_1",
            former_codes: [],
          },
        }),
      },
    );
    render(CatalogueDetailPage);
    const control = await screen.findByRole("switch", {
      name: "Holds other things",
    });
    expect(control.getAttribute("aria-checked")).toBe("false");
    await fireEvent.click(control);
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Now a container. It appears in Places and as a destination.",
        "positive",
      ),
    );
    expect(commandBodies()[0]!.commands).toEqual([
      {
        op: "set_container",
        node: detail.id,
        value: true,
        expected_version: 1,
      },
    ]);
    expect(
      screen
        .getByRole("switch", { name: "Holds other things" })
        .getAttribute("aria-checked"),
    ).toBe("true");
    expect(document.querySelector(".record-code")?.textContent).toBe(
      "#container_1",
    );
  });

  it("offers active kinds except books and documents, and sends a changed kind", async () => {
    mockRecord(detail, { kinds: [thing, box, book, documentKind] });
    render(CatalogueDetailPage);
    await fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const kind = screen.getByRole("combobox", { name: "Kind" });
    expect(
      Array.from(
        kind.querySelectorAll("option"),
        (option) => option.textContent,
      ),
    ).toEqual(["Thing", "Box"]);
    expect(kind).toHaveProperty("disabled", false);
    await fireEvent.change(kind, { target: { value: "box" } });
    await fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(commandBodies().flatMap((body) => body.commands)).toEqual([
        {
          node: detail.id,
          op: "set_kind",
          kind: "box",
          expected_version: detail.version,
        },
      ]),
    );
  });

  it("shows a book's kind but leaves changing it to review", async () => {
    mockRecord(
      { ...detail, kind: book },
      { kinds: [thing, box, book, documentKind] },
    );
    render(CatalogueDetailPage);
    await fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const kind = screen.getByRole("combobox", { name: /^Kind/ });
    expect(kind).toHaveProperty("disabled", true);
    expect((kind as HTMLSelectElement).value).toBe("book");
    expect(
      screen.getByText("Books and documents change kind through review."),
    ).toBeTruthy();
    expect(kind.textContent).not.toContain("Document");
    await fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    // Nothing changed, so nothing is sent; above all no kind change.
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull(),
    );
    expect(commandBodies()).toEqual([]);
  });

  it("lists coded containers as locations, never the record itself or anything inside it", async () => {
    const place = (
      id: string,
      name: string,
      parent_id: string | null,
      is_container: boolean,
      code: string | null = null,
    ): LocationNode => ({
      id,
      parent_id,
      name,
      kind: is_container ? box : thing,
      record_state: "ready",
      version: 1,
      direct_child_count: 0,
      holds_items: false,
      is_container,
      code,
    });
    mockRecord(
      { ...detail, parent_id: "home" },
      {
        tree: [
          place("home", "Home", null, true, "1"),
          place(detail.id, "Audio test", "home", true, "12"),
          place("inner", "Inner pouch", detail.id, true, "13"),
          place("bag", "Loose bag", "home", false),
          place("shelf", "Shelf", "home", true, "shelf_1"),
        ],
      },
    );
    render(CatalogueDetailPage);
    await fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const location = screen.getByRole("combobox", { name: "Location" });
    expect(
      Array.from(
        location.querySelectorAll("option"),
        (option) => option.textContent,
      ),
    ).toEqual(["Loose / unassigned", "Home #1", "Shelf #shelf_1"]);
    expect((location as HTMLSelectElement).value).toBe("home");
  });

  it("keeps the record and the edits being typed on screen while it reloads", async () => {
    mockRecord(
      { ...detail, labels: [activeLabel] },
      {
        labelMarking: () => ({}),
        afterLabelMarking: {
          ...detail,
          description: "Described on another device",
          labels: [{ ...activeLabel, marking_method: "printed", version: 2 }],
        },
      },
    );
    render(CatalogueDetailPage);
    await fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const name = screen.getByLabelText("Name") as HTMLInputElement;
    await fireEvent.input(name, { target: { value: "Typed name" } });

    const select = screen.getByRole("combobox", {
      name: "Physical label type",
    }) as HTMLSelectElement;
    select.value = "printed";
    await fireEvent.change(select);
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Physical label type updated.",
        "positive",
      ),
    );

    expect(screen.queryByText("Opening record…")).toBeNull();
    expect(screen.getByLabelText("Name")).toBe(name);
    expect(name.value).toBe("Typed name");
    expect(
      (screen.getByLabelText("Description") as HTMLTextAreaElement).value,
    ).toBe("Described on another device");
  });

  it("asks before Cancel throws record edits away, and only when there are some", async () => {
    mockRecord(detail);
    render(CatalogueDetailPage);
    render(ConfirmHost);
    const edit = async () =>
      fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const cancel = () =>
      fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    await edit();
    await cancel();
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(screen.queryByLabelText("Name")).toBeNull();

    await edit();
    await fireEvent.input(screen.getByLabelText("Name"), {
      target: { value: "Typed name" },
    });
    await cancel();
    await fireEvent.click(
      within(
        await screen.findByRole("alertdialog", {
          name: "Discard unsaved changes?",
        }),
      ).getByRole("button", { name: "Keep editing" }),
    );
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe(
      "Typed name",
    );

    await cancel();
    await fireEvent.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", {
        name: "Discard changes",
      }),
    );
    await waitFor(() => expect(screen.queryByLabelText("Name")).toBeNull());
    await edit();
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe(
      detail.provisional_name ?? "",
    );
  });

  it("lets untouched edit fields follow a refresh, so Cancel need not ask", async () => {
    mockRecord(detail, {
      command: () => ({
        receipt: receipt("assign_code", "4"),
        next: {
          ...detail,
          version: 2,
          code: "4",
          former_codes: [],
          provisional_name: "Renamed on another device",
        },
      }),
    });
    render(CatalogueDetailPage);
    render(ConfirmHost);
    await fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    await fireEvent.click(
      within(await codeCard()).getByRole("button", {
        name: "Assign next code",
      }),
    );
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith("Code 4 assigned.", "positive"),
    );

    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe(
      "Renamed on another device",
    );
    await fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(screen.queryByLabelText("Name")).toBeNull();
  });

  it("asks before another tab throws document corrections away", async () => {
    const revision = {
      page_count: 1,
      id: "revision-1",
      node_id: detail.id,
      supersedes_id: null,
      stage_run_id: null,
      source_kind: "extraction",
      review_state: "accepted",
      is_current: true,
      completeness: "complete" as const,
      created_at: "2026-12-01T10:00:00Z",
      source_digest: "digest",
      recipe: "recipe",
      source_manifest: [],
      metadata: {},
      plain_text: "Hello",
      pages: [
        {
          page_id: "page-1",
          status: "readable" as const,
          html: "<p>Hello</p>",
          markdown: "Hello",
          plain_text: "Hello",
          uncertainties: [],
        },
      ],
    };
    mockRecord({
      ...detail,
      document: {
        current: revision,
        revisions: [revision],
        pending_revisions: [],
      },
    });
    render(CatalogueDetailPage);
    render(ConfirmHost);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Correct text or page order" }),
    );
    await fireEvent.input(screen.getByLabelText("HTML for page 1"), {
      target: { value: "<p>Hallo</p>" },
    });
    const overview = () =>
      fireEvent.click(screen.getByRole("button", { name: "Overview" }));

    await overview();
    await fireEvent.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", {
        name: "Keep editing",
      }),
    );
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(
      (screen.getByLabelText("HTML for page 1") as HTMLTextAreaElement).value,
    ).toBe("<p>Hallo</p>");

    await overview();
    await fireEvent.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", {
        name: "Discard changes",
      }),
    );
    await waitFor(() =>
      expect(screen.queryByLabelText("HTML for page 1")).toBeNull(),
    );
  });

  it("puts the physical label choice back when the change fails", async () => {
    mockRecord(
      { ...detail, labels: [activeLabel] },
      {
        labelMarking: () => {
          throw new Error("The label service is unavailable");
        },
      },
    );
    render(CatalogueDetailPage);
    const select = (await screen.findByRole("combobox", {
      name: "Physical label type",
    })) as HTMLSelectElement;
    select.value = "printed";
    await fireEvent.change(select);
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "The label service is unavailable",
        "danger",
      ),
    );
    await waitFor(() => expect(select.value).toBe("unrecorded"));
    expect(
      (
        screen.getByRole("combobox", {
          name: "Physical label type",
        }) as HTMLSelectElement
      ).value,
    ).toBe("unrecorded");
  });
});
