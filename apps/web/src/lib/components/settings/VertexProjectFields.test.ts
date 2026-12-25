// @vitest-environment jsdom

import { cleanup, render, screen } from "@testing-library/svelte";
import { afterEach, describe, expect, it } from "vitest";

import VertexProjectFields from "./VertexProjectFields.svelte";

afterEach(() => cleanup());

describe("Vertex project fields", () => {
  it("locks the duplicate project field for a service-account credential", () => {
    render(VertexProjectFields, {
      props: {
        authStrategy: "service_account",
        project: "from-json",
        location: "global",
      },
    });

    const project = screen.getByLabelText(
      "Google Cloud project",
    ) as HTMLInputElement;
    expect(project.disabled).toBe(true);
    expect(project.value).toBe("from-json");
    expect(
      screen.getByText("Read from project_id in the credential."),
    ).toBeTruthy();
  });

  it("keeps the project editable for a bearer token", () => {
    render(VertexProjectFields, {
      props: { authStrategy: "bearer_token", project: "", location: "global" },
    });

    expect(
      (screen.getByLabelText("Google Cloud project") as HTMLInputElement)
        .disabled,
    ).toBe(false);
  });
});
