import { beforeEach, describe, expect, it, vi } from "vitest";
import type { LabelTemplateRevision } from "$lib/api/types";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock("$lib/api/client", () => ({ api: apiMock }));

import {
  pendingTemplateActivation,
  resumeTemplateActivation,
} from "./templateActivation";

function draftFields() {
  return {
    human_code: true,
    name: true,
    kind: true,
    breadcrumb: false,
  };
}

function serverTemplate(
  overrides: Partial<LabelTemplateRevision["specification"]> = {},
): LabelTemplateRevision {
  return {
    id: "template-new",
    stable_key: "custom",
    revision: 2,
    display_name: "Custom label",
    layout_family: "adaptive",
    specification: {
      schema_version: 1,
      layout: "adaptive",
      code: {
        format: "qr",
        payload: "label_token",
        error_correction: "Q",
        quiet_zone_modules: 4,
        minimum_module_dots: 2,
        preferred_module_dots: 3,
      },
      fields: {
        human_code: true,
        code: true,
        name: true,
        kind: true,
        breadcrumb: false,
      },
      margins_mm: 2.5,
      orientation: "auto",
      ...overrides,
    },
    lifecycle_state: "active",
    activated_at: "2026-10-06T00:00:00Z",
    retired_at: null,
    created_at: "2026-10-06T00:00:00Z",
  };
}

beforeEach(() => {
  apiMock.mockReset();
});

describe("label template activation recovery", () => {
  it("sends the server-defaulted code field when the editor draft omits it", () => {
    const pending = pendingTemplateActivation({
      id: "template-new",
      key: "custom",
      name: "Custom label",
      layout: "adaptive",
      ecc: "Q",
      margin: 2.5,
      fields: draftFields(),
      profiles: [],
      policy: null,
      profileId: "",
      mode: "ask",
      copies: 1,
    });

    expect(pending.template.specification.fields.code).toBe(true);
  });

  it("keeps an explicit code choice from the draft", () => {
    const pending = pendingTemplateActivation({
      id: "template-new",
      key: "custom",
      name: "Custom label",
      layout: "adaptive",
      ecc: "Q",
      margin: 2.5,
      fields: { ...draftFields(), code: false },
      profiles: [],
      policy: null,
      profileId: "",
      mode: "ask",
      copies: 1,
    });

    expect(pending.template.specification.fields.code).toBe(false);
  });

  it("recognises the server template after a lost create response", async () => {
    const pending = pendingTemplateActivation({
      id: "template-new",
      key: "custom",
      name: "Custom label",
      layout: "adaptive",
      ecc: "Q",
      margin: 2.5,
      fields: draftFields(),
      profiles: [],
      policy: null,
      profileId: "",
      mode: "ask",
      copies: 1,
    });
    const created = serverTemplate();
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/label-templates") return [created];
      throw new Error(`Unexpected request ${path}`);
    });

    const recovered = await resumeTemplateActivation(pending);

    expect(recovered).toEqual(created);
    expect(apiMock).toHaveBeenCalledTimes(1);
    expect(apiMock).toHaveBeenCalledWith("/label-templates");
  });

  it("still rejects a server template whose fields differ", async () => {
    const pending = pendingTemplateActivation({
      id: "template-new",
      key: "custom",
      name: "Custom label",
      layout: "adaptive",
      ecc: "Q",
      margin: 2.5,
      fields: draftFields(),
      profiles: [],
      policy: null,
      profileId: "",
      mode: "ask",
      copies: 1,
    });
    const changed = serverTemplate({
      fields: {
        human_code: true,
        code: true,
        name: false,
        kind: true,
        breadcrumb: false,
      },
    });
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/label-templates") return [changed];
      throw new Error(`Unexpected request ${path}`);
    });

    await expect(resumeTemplateActivation(pending)).rejects.toThrow(
      "The saved template changed or was retired.",
    );
  });
});
