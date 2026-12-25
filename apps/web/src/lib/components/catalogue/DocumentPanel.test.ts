// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DocumentRevision, NodeDetail } from "$lib/api/types";
import ConfirmHost from "$lib/components/ConfirmHost.svelte";
import DocumentPanel from "./DocumentPanel.svelte";

vi.mock("$lib/api/client", () => ({
  api: vi.fn(),
  ApiError: class extends Error {},
  mediaUrl: (id: string) => `/media/${id}`,
}));

const revision: DocumentRevision = {
  page_count: 1,
  id: "revision-1",
  node_id: "record-1",
  supersedes_id: null,
  stage_run_id: null,
  source_kind: "extraction",
  review_state: "accepted",
  is_current: true,
  completeness: "complete",
  created_at: "2026-12-01T10:00:00Z",
  source_digest: "digest",
  recipe: "recipe",
  source_manifest: [],
  metadata: {},
  plain_text: "Hello",
  pages: [
    {
      page_id: "page-1",
      status: "readable",
      html: "<p>Hello</p>",
      markdown: "Hello",
      plain_text: "Hello",
      uncertainties: [],
    },
  ],
};

const node = {
  id: "record-1",
  version: 1,
  document: { current: revision, revisions: [revision], pending_revisions: [] },
} as unknown as NodeDetail;

describe("document corrections", () => {
  afterEach(cleanup);

  it("asks before Cancel throws corrections away, and only when there are some", async () => {
    const ondirty = vi.fn();
    render(DocumentPanel, {
      props: { node, onchanged: async () => {}, ondirty },
    });
    render(ConfirmHost);
    const correct = () =>
      screen.getByRole("button", { name: "Correct text or page order" });

    await fireEvent.click(correct());
    await fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(correct()).toBeTruthy();

    await fireEvent.click(correct());
    await fireEvent.input(screen.getByLabelText("HTML for page 1"), {
      target: { value: "<p>Hallo</p>" },
    });
    await waitFor(() => expect(ondirty).toHaveBeenLastCalledWith(true));
    await fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    const question = await screen.findByRole("alertdialog", {
      name: "Discard unsaved changes?",
    });
    await fireEvent.click(
      within(question).getByRole("button", { name: "Keep editing" }),
    );
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(
      (screen.getByLabelText("HTML for page 1") as HTMLTextAreaElement).value,
    ).toBe("<p>Hallo</p>");

    await fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await fireEvent.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", {
        name: "Discard changes",
      }),
    );
    await waitFor(() => expect(correct()).toBeTruthy());
    expect(ondirty).toHaveBeenLastCalledWith(false);
  });
});
