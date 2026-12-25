import { beforeEach, describe, expect, it, vi } from "vitest";
import type { CatalogueCommandReceipt } from "$lib/api/types";
import { runCatalogueCommands } from "./catalogueCommands";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock("$lib/api/client", () => ({ api: apiMock }));

const receipt: CatalogueCommandReceipt = {
  operation_id: "operation",
  dry_run: false,
  applied: true,
  results: [
    {
      index: 0,
      op: "assign_code",
      node_id: "record-1",
      changed: true,
      summary: "Assigned code 4",
      code: "4",
      previous_code: null,
    },
  ],
  nodes: [],
};

beforeEach(() => {
  apiMock.mockReset();
  apiMock.mockResolvedValue(receipt);
});

describe("catalogue command batches", () => {
  it("posts the commands with a fresh operation ID and returns the receipt", async () => {
    const commands = [
      { op: "assign_code" as const, node: "record-1", expected_version: 3 },
    ];
    await expect(runCatalogueCommands(commands)).resolves.toBe(receipt);
    await runCatalogueCommands(commands);
    expect(apiMock).toHaveBeenCalledTimes(2);
    const [path, request] = apiMock.mock.calls[0]!;
    expect(path).toBe("/catalogue/commands");
    expect(request).toMatchObject({
      method: "POST",
      json: { dry_run: false, commands },
    });
    expect(request.json.operation_id).toMatch(/^[0-9a-f-]{36}$/);
    expect(apiMock.mock.calls[1]![1].json.operation_id).not.toBe(
      request.json.operation_id,
    );
  });

  it("forwards a dry run and a retained operation ID", async () => {
    await runCatalogueCommands([{ op: "clear_code", node: "code:12" }], {
      dryRun: true,
      operationId: "retained-operation",
    });
    expect(apiMock).toHaveBeenCalledWith("/catalogue/commands", {
      method: "POST",
      json: {
        operation_id: "retained-operation",
        dry_run: true,
        commands: [{ op: "clear_code", node: "code:12" }],
      },
    });
  });

  it("lets the server's failure reach the caller unchanged", async () => {
    const failure = new Error("Command 0 (set_code) failed: invalid code");
    apiMock.mockRejectedValueOnce(failure);
    await expect(
      runCatalogueCommands([
        { op: "set_code", node: "record-1", code: "a b!" },
      ]),
    ).rejects.toBe(failure);
  });
});
