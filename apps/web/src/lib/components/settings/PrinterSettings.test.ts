// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  LabelTemplateRevision,
  PrinterProfile,
  PrintingPolicy,
} from "$lib/api/types";
import { answerConfirmation, confirmation } from "$lib/confirm.svelte";
import PrinterSettings from "./PrinterSettings.svelte";

const { apiMock, notifyMock, newUuidMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  notifyMock: vi.fn(),
  newUuidMock: vi.fn(),
}));
vi.mock("$lib/api/client", () => ({ api: apiMock }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/browserCrypto", () => ({ newUuid: newUuidMock }));

import {
  catalogue,
  media,
  template,
  profile,
  policy,
} from "../../../../e2e/fixtures/printer";

beforeEach(() => {
  apiMock.mockReset();
  notifyMock.mockReset();
  newUuidMock.mockReset();
  let allocated = 0;
  newUuidMock.mockImplementation(() => `generated-${++allocated}`);
});
afterEach(cleanup);

function mockServer(
  failure:
    | "profile"
    | "policy"
    | "create"
    | "lost-create"
    | "lost-profile"
    | "lost-policy"
    | null,
) {
  let currentProfile = profile();
  let currentPolicy = policy();
  let templates = [template()];
  let failed = false;
  const writes: Array<{
    path: string;
    method: string;
    json: Record<string, unknown>;
  }> = [];
  apiMock.mockImplementation(
    async (
      path: string,
      options?: { method: string; json: Record<string, unknown> },
    ) => {
      if (!options) {
        const reads: Record<string, unknown> = {
          "/printer-catalog": catalogue,
          "/printer-media?include_archived=true": media,
          "/print-agents": [],
          "/printer-profiles": [currentProfile],
          "/label-templates": templates,
          "/label-templates?include_retired=true": templates,
          "/printing-policy": currentPolicy,
          "/print-jobs?limit=30": { jobs: [] },
        };
        if (!(path in reads)) throw new Error(`Unexpected read ${path}`);
        return structuredClone(reads[path]);
      }
      options = {
        ...options,
        json: JSON.parse(JSON.stringify(options.json)) as Record<
          string,
          unknown
        >,
      };
      writes.push({ path, ...options });
      if (path === "/printer-media")
        return {
          ...options.json,
          source_catalog_key: null,
          archived_at: null,
          created_at: "2026-10-06",
          updated_at: "2026-10-06",
        };
      if (path === "/label-templates") {
        if (failure === "create" && !failed) {
          failed = true;
          throw new Error("Template save failed");
        }
        if (templates.some((t) => t.id === options.json.id))
          throw new Error("Template ID conflict");
        const created = template({
          display_name: options.json.display_name as string,
          stable_key: options.json.stable_key as string,
          id: options.json.id as string,
          revision: templates.length + 1,
          specification: options.json
            .specification as LabelTemplateRevision["specification"],
        });
        templates = [...templates, created];
        if (failure === "lost-create" && !failed) {
          failed = true;
          throw new Error("Template response lost");
        }
        return structuredClone(created);
      }
      if (path === "/printer-profiles/profile-1") {
        if (failure === "profile" && !failed) {
          failed = true;
          throw new Error("Profile save failed");
        }
        if (options.json.expected_version !== currentProfile.version)
          throw new Error("Profile version conflict");
        currentProfile = {
          ...currentProfile,
          ...options.json,
          version: currentProfile.version + 1,
        } as PrinterProfile;
        if (failure === "lost-profile" && !failed) {
          failed = true;
          throw new Error("Profile response lost");
        }
        return structuredClone(currentProfile);
      }
      if (path === "/printing-policy") {
        if (failure === "policy" && !failed) {
          failed = true;
          throw new Error("Policy save failed");
        }
        if (options.json.expected_version !== currentPolicy.version)
          throw new Error("Policy version conflict");
        currentPolicy = {
          ...currentPolicy,
          ...options.json,
          version: currentPolicy.version + 1,
        } as PrintingPolicy;
        if (failure === "lost-policy" && !failed) {
          failed = true;
          throw new Error("Policy response lost");
        }
        return structuredClone(currentPolicy);
      }
      throw new Error(`Unexpected write ${path}`);
    },
  );
  return {
    writes,
    changeProfile: (changes: Partial<PrinterProfile>) => {
      currentProfile = {
        ...currentProfile,
        ...changes,
        version: currentProfile.version + 1,
      };
    },
    changePolicy: (changes: Partial<PrintingPolicy>) => {
      currentPolicy = {
        ...currentPolicy,
        ...changes,
        version: currentPolicy.version + 1,
      };
    },
    addTemplate: (changes: Partial<LabelTemplateRevision>) => {
      templates = [...templates, template(changes)];
    },
    retireTemplate: () => {
      templates[1].lifecycle_state = "retired";
    },
    state: () => ({ currentProfile, currentPolicy, templates }),
  };
}
async function openTemplate() {
  render(PrinterSettings);
  await fireEvent.click(
    await screen.findByRole("button", { name: "Label content" }),
  );
  await fireEvent.input(screen.getByLabelText("Margin (mm)"), {
    target: { value: "2.5" },
  });
  await fireEvent.click(screen.getByLabelText("Full location path"));
}
async function submitTemplate() {
  const form = screen.getByLabelText("Template name").closest("form");
  if (!form) throw new Error("Template form missing");
  await fireEvent.submit(form);
}

describe("printer settings partial saves", () => {
  it("resumes policy attachment after an acknowledged template/profile save without creating another revision or repeating the profile patch", async () => {
    const server = mockServer("policy");
    await openTemplate();
    await submitTemplate();
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith("Policy save failed", "danger"),
    );
    expect(server.state().currentProfile).toMatchObject({
      version: 2,
      default_template_revision: 2,
    });
    expect(server.state().currentPolicy).toMatchObject({
      version: 1,
      default_template_revision: 1,
    });
    await submitTemplate();
    await waitFor(() =>
      expect(notifyMock.mock.calls.length).toBeGreaterThanOrEqual(2),
    );
    expect(
      server.writes.filter((w) => w.path === "/label-templates"),
    ).toHaveLength(1);
    expect(
      server.writes.filter((w) => w.path === "/printer-profiles/profile-1"),
    ).toHaveLength(1);
    expect(
      server.writes.filter((w) => w.path === "/printing-policy"),
    ).toHaveLength(2);
    expect(server.state().templates).toHaveLength(2);
    expect(server.state().currentPolicy).toMatchObject({
      version: 2,
      default_template_revision: 2,
    });
  });
  it.each([
    "create",
    "profile",
    "lost-create",
    "lost-profile",
    "lost-policy",
  ] as const)(
    "recovers %s with one UUID and one applied revision",
    async (failure) => {
      const server = mockServer(failure);
      await openTemplate();
      await submitTemplate();
      await waitFor(() => expect(notifyMock).toHaveBeenCalledTimes(1));
      expect(
        screen.getByLabelText("Margin (mm)").closest("fieldset")?.disabled,
      ).toBe(true);
      expect(
        (screen.getByLabelText("Margin (mm)") as HTMLInputElement).value,
      ).toBe("2.5");
      // Closing cannot discard an operation that may already have committed.
      await fireEvent.click(
        screen.getByText("Close", { selector: "button", exact: true }),
      );
      await fireEvent.click(
        screen.getByRole("button", { name: "Resume label save" }),
      );
      expect(
        (screen.getByLabelText("Full location path") as HTMLInputElement)
          .checked,
      ).toBe(true);
      await submitTemplate();
      await waitFor(() =>
        expect(notifyMock).toHaveBeenCalledWith(
          "Template standard r2 activated.",
          "positive",
        ),
      );
      expect(server.state().templates).toHaveLength(2);
      expect(server.state().currentProfile.version).toBe(2);
      expect(server.state().currentPolicy.version).toBe(2);
      expect(newUuidMock).toHaveBeenCalledTimes(1);
      expect(
        new Set(
          server.writes
            .filter((w) => w.path === "/label-templates")
            .map((w) => w.json.id),
        ).size,
      ).toBe(1);
    },
  );

  it.each(["profile", "policy"] as const)(
    "stops rather than overwriting conflicting %s edits",
    async (phase) => {
      const server = mockServer(phase);
      await openTemplate();
      await submitTemplate();
      await waitFor(() => expect(notifyMock).toHaveBeenCalledTimes(1));
      if (phase === "profile")
        server.changeProfile({ default_template_revision: 9 });
      else server.changePolicy({ default_copies: 7 });
      const writesBefore = server.writes.length;
      await submitTemplate();
      await waitFor(() =>
        expect(notifyMock).toHaveBeenCalledWith(
          expect.stringContaining("changed on another client"),
          "danger",
        ),
      );
      expect(server.writes).toHaveLength(writesBefore);
      expect(
        (
          screen.getByRole("button", {
            name: "Resume save",
          }) as HTMLButtonElement
        ).disabled,
      ).toBe(false);
      await fireEvent.click(
        screen.getByRole("button", { name: "Stop recovery and reload" }),
      );
      await screen.findByRole("button", { name: "Label content" });
      expect(server.state().templates).toHaveLength(2);
    },
  );

  it("moves only what uses an edited template to its new revision", async () => {
    const server = mockServer(null);
    server.addTemplate({
      id: "shelf-1",
      stable_key: "shelf",
      display_name: "Shelf label",
    });
    server.changeProfile({ default_template_key: "shelf" });
    render(PrinterSettings);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Edit Shelf label" }),
    );
    expect(
      (screen.getByLabelText("Stable key") as HTMLInputElement).disabled,
    ).toBe(true);
    await submitTemplate();
    await waitFor(() =>
      expect(server.writes.map((write) => write.path)).toEqual([
        "/label-templates",
        "/printer-profiles/profile-1",
      ]),
    );
    expect(server.state().currentPolicy).toMatchObject({
      default_template_key: "standard",
      default_template_revision: 1,
    });
  });

  it("points new labels at an edited template that they use, whatever the printer uses", async () => {
    const server = mockServer(null);
    server.addTemplate({
      id: "shelf-1",
      stable_key: "shelf",
      display_name: "Shelf label",
    });
    server.changeProfile({ default_template_key: "shelf" });
    render(PrinterSettings);
    await fireEvent.click(
      await screen.findByRole("button", {
        name: `Edit ${template().display_name}`,
      }),
    );
    await submitTemplate();
    await waitFor(() =>
      expect(server.writes.map((write) => write.path)).toEqual([
        "/label-templates",
        "/printing-policy",
      ]),
    );
  });

  it("does not attach a revision retired during recovery", async () => {
    const server = mockServer("profile");
    await openTemplate();
    await submitTemplate();
    await waitFor(() => expect(notifyMock).toHaveBeenCalledTimes(1));
    server.retireTemplate();
    const writesBefore = server.writes.length;
    await submitTemplate();
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        expect.stringContaining("retired"),
        "danger",
      ),
    );
    expect(server.writes).toHaveLength(writesBefore);
  });
  it("serializes edited profile fields with the current version and preserves them after failure", async () => {
    const server = mockServer("profile");
    render(PrinterSettings);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Configure" }),
    );
    await fireEvent.input(screen.getByLabelText("Friendly name"), {
      target: { value: "  Studio printer  " },
    });
    const form = screen.getByLabelText("Friendly name").closest("form");
    if (!form) throw new Error("Profile form missing");
    await fireEvent.submit(form);
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith("Profile save failed", "danger"),
    );
    expect(
      (screen.getByLabelText("Friendly name") as HTMLInputElement).value,
    ).toBe("  Studio printer  ");
    expect(server.writes[0].json).toEqual({
      expected_version: 1,
      display_name: "Studio printer",
      catalog_model_key: "fixture-printer",
      media_profile_id: null,
      catalog_media_key: "fixture-stock",
      assigned_agent_id: null,
      default_template_key: "standard",
      default_template_revision: 1,
      setting_overrides: { density: 3 },
    });
    await fireEvent.submit(form);
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Printer profile updated.",
        "positive",
      ),
    );
    expect(server.writes[1].json).toEqual(server.writes[0].json);
  });

  it("serializes continuous custom stock without a height or gap", async () => {
    const server = mockServer(null);
    render(PrinterSettings);
    await fireEvent.click(await screen.findByRole("button", { name: "Stock" }));
    await fireEvent.input(screen.getByLabelText("Name", { exact: true }), {
      target: { value: " Roll " },
    });
    await fireEvent.input(screen.getByLabelText("Stable key"), {
      target: { value: "roll" },
    });
    await fireEvent.change(screen.getByLabelText("Stock type"), {
      target: { value: "continuous" },
    });
    await fireEvent.input(screen.getByLabelText("Width (mm)"), {
      target: { value: "40" },
    });
    const form = screen.getByLabelText("Name", { exact: true }).closest("form");
    if (!form) throw new Error("Media form missing");
    await fireEvent.submit(form);
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith("Label stock saved.", "positive"),
    );
    expect(server.writes[0].json).toEqual({
      id: "generated-1",
      stable_key: "roll",
      display_name: "Roll",
      media_type: "continuous",
      shape: "rectangle",
      width_mm: 40,
      height_mm: null,
      gap_mm: 0,
      preferred_rotation: "auto",
    });
  });
});

describe("printer settings loading", () => {
  function readsWith(overrides: Record<string, () => unknown> = {}) {
    const base: Record<string, () => unknown> = {
      "/printer-catalog": () => catalogue,
      "/printer-media?include_archived=true": () => media,
      "/print-agents": () => [],
      "/printer-profiles": () => [profile()],
      "/label-templates?include_retired=true": () => [template()],
      "/printing-policy": () => policy(),
      "/print-jobs?limit=30": () => ({ jobs: [] }),
      ...overrides,
    };
    apiMock.mockImplementation(async (path: string) => {
      const read = base[path];
      if (!read) throw new Error(`Unexpected read ${path}`);
      return structuredClone(read());
    });
  }

  it("keeps what loaded when one source fails and never calls the failed one empty", async () => {
    let queueDown = true;
    readsWith({
      "/print-jobs?limit=30": () => {
        if (queueDown) throw new Error("Queue unavailable");
        return { jobs: [] };
      },
    });
    render(PrinterSettings);

    await screen.findByText("Could not load the print queue.");
    expect(screen.getByText("Queue unavailable")).toBeTruthy();
    expect(screen.getAllByText(profile().display_name).length).toBeGreaterThan(
      0,
    );
    expect(screen.queryByText("No labels have been queued yet.")).toBeNull();

    queueDown = false;
    await fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText("No labels have been queued yet.");
    expect(screen.queryByText("Could not load the print queue.")).toBeNull();
  });

  it("drops an unsaved policy edit when another device changed the policy", async () => {
    let reads = 0;
    readsWith({
      "/printing-policy": () => {
        reads += 1;
        return reads === 1
          ? policy()
          : { ...policy(), version: policy().version + 1, default_copies: 2 };
      },
    });
    render(PrinterSettings);
    await fireEvent.input(await screen.findByLabelText("Copies"), {
      target: { value: "3" },
    });

    await fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() =>
      expect((screen.getByLabelText("Copies") as HTMLInputElement).value).toBe(
        "2",
      ),
    );
    expect(notifyMock).toHaveBeenCalledWith(
      expect.stringContaining("changed on another device"),
      "warning",
    );
  });

  it("keeps an unsaved default copies edit when the tab refreshes", async () => {
    readsWith();
    render(PrinterSettings);
    const copies = (await screen.findByLabelText("Copies")) as HTMLInputElement;
    await fireEvent.input(copies, { target: { value: "3" } });

    await fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() =>
      expect(
        apiMock.mock.calls.filter(([path]) => path === "/printing-policy"),
      ).toHaveLength(2),
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Refresh" })).toHaveProperty(
        "disabled",
        false,
      ),
    );

    // Query again: the old code swapped the whole tab for a loading card.
    expect((screen.getByLabelText("Copies") as HTMLInputElement).value).toBe(
      "3",
    );
    expect(screen.getAllByText(profile().display_name).length).toBeGreaterThan(
      0,
    );
  });

  it("offers every built-in stock when the model does not restrict it", async () => {
    readsWith({
      "/printer-catalog": () => ({
        ...catalogue,
        models: catalogue.models.map((model) => ({
          ...model,
          media_preset_keys: [],
        })),
      }),
    });
    render(PrinterSettings);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Configure" }),
    );
    const stock =
      await screen.findByLabelText<HTMLSelectElement>("Loaded label stock");
    expect([...stock.options].map((option) => option.value)).toContain(
      "catalog:fixture-stock",
    );
  });

  it("asks before retiring a printer", async () => {
    readsWith({
      "/printer-profiles/profile-1/retire": () => ({}),
    });
    render(PrinterSettings);
    const retire = await screen.findByRole("button", {
      name: `Retire ${profile().display_name}`,
    });
    const retired = () =>
      apiMock.mock.calls.some(([path]) => String(path).endsWith("/retire"));

    await fireEvent.click(retire);
    expect(confirmation.current?.title).toBe(
      `Retire ${profile().display_name}?`,
    );
    answerConfirmation(false);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(retired()).toBe(false);

    await fireEvent.click(retire);
    answerConfirmation(true);
    await waitFor(() => expect(retired()).toBe(true));
  });
});
