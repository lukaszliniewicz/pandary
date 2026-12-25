import { describe, expect, it } from "vitest";
import { integrationImportCommand } from "./integrations";

describe("integration import command", () => {
  it("quotes user-entered names and keeps the credential out of the command", () => {
    const command = integrationImportCommand("https://pandary.example", {
      id: "token",
      name: "Grandpa's $(touch nope) album",
      workspace_id: "workspace",
      workspace_slug: "home",
      scopes: ["catalogue:read"],
      created_at: "2026-01-01T00:00:00Z",
      expires_at: "2099-01-01T00:00:00Z",
      revoked_at: null,
      last_used_at: null,
    });
    expect(command).toContain("--name 'Grandpa'\\''s $(touch nope) album'");
    expect(command.endsWith("--token")).toBe(true);
    expect(command).not.toContain("pdy_it_");
  });
});
