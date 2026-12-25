import { api } from "$lib/api/client";
import type { CatalogueCommand, CatalogueCommandReceipt } from "$lib/api/types";
import { newUuid } from "$lib/browserCrypto";

export interface CatalogueCommandOptions {
  /** Execute and roll back, returning the receipt the batch would produce. */
  dryRun?: boolean;
  /**
   * Reuse an operation ID when retrying the same batch after an ambiguous
   * failure, so the server replays it instead of applying it twice.
   */
  operationId?: string;
}

/** Applies 1-200 catalogue commands in one server transaction. */
export function runCatalogueCommands(
  commands: CatalogueCommand[],
  options: CatalogueCommandOptions = {},
): Promise<CatalogueCommandReceipt> {
  return api<CatalogueCommandReceipt>("/catalogue/commands", {
    method: "POST",
    json: {
      operation_id: options.operationId ?? newUuid(),
      dry_run: options.dryRun ?? false,
      commands,
    },
  });
}

/**
 * Sends batches for one dialog. The same batch sent again after a lost answer
 * counts once, and the server repeats its first receipt.
 */
export function repeatableCommands(): (
  commands: CatalogueCommand[],
) => Promise<CatalogueCommandReceipt> {
  let last = { content: "", operationId: "" };
  return async (commands) => {
    const content = JSON.stringify(commands);
    if (last.content !== content) last = { content, operationId: newUuid() };
    const receipt = await runCatalogueCommands(commands, {
      operationId: last.operationId,
    });
    last = { content: "", operationId: "" };
    return receipt;
  };
}
