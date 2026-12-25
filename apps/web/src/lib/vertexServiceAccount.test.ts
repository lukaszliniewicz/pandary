import { describe, expect, it } from "vitest";

import { parseVertexServiceAccount } from "./vertexServiceAccount";

describe("Vertex service-account credentials", () => {
  it("extracts the project identifier from one credential object", () => {
    expect(
      parseVertexServiceAccount(
        JSON.stringify({
          type: "service_account",
          project_id: "pandary-vertex-project",
          client_email: "pandary@example.test",
        }),
      ).project_id,
    ).toBe("pandary-vertex-project");
  });

  it("rejects malformed JSON before a credential can be submitted", () => {
    expect(() => parseVertexServiceAccount("{ definitely not json")).toThrow(
      "The service account JSON is not valid JSON.",
    );
  });

  it("requires project_id instead of accepting a duplicate manual field", () => {
    expect(() =>
      parseVertexServiceAccount(JSON.stringify({ type: "service_account" })),
    ).toThrow("The service account JSON does not contain project_id.");
  });
});
