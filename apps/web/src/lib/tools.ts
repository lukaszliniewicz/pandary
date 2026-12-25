import type { ToolConnection } from "$lib/api/types";

export type ToolAdapter =
  | "book_catalogues"
  | "google_books"
  | "open_library"
  | "jina_search_reader"
  | "jina_search";
export interface ToolDefinition {
  name: string;
  description: string;
  privacy_class: string;
  default_timeout_seconds: number;
  default_result_bytes: number;
}
export interface GrantDraft {
  tool_name: string;
  tool_connection_id: string;
  execution_mode: "automatic" | "explicit_request" | "test_lab_only" | "denied";
}
export interface ConnectionDraft {
  adapterType: ToolAdapter;
  connectionName: string;
  endpoint: string;
  apiKey: string;
  contact: string;
  readerEndpoint: string;
  privacyNotes: string;
  requestsPerMinute: number;
  concurrencyLimit: number;
  cacheEnabled: boolean;
  cacheTtlHours: number;
  staleIfErrorHours: number;
  estimatedCostPerCall: number | undefined;
}
export interface PolicyDraft {
  policyKey: string;
  policyName: string;
  maximumCalls: number;
  maximumSeconds: number;
  maximumCost: number | undefined;
  maximumQueryCharacters: number;
  allowBookFallback: boolean;
  allowSensitiveQueries: boolean;
  permittedDomains: string;
  grants: GrantDraft[];
}

export function toolCredentials(adapterType: string, key: string) {
  return adapterType === "google_books"
    ? { google_books_api_key: key }
    : { api_key: key };
}

/** Fresh payload values; credentials are never cached by this module. */
export function toolConnectionPayload(draft: ConnectionDraft, id: string) {
  const key = draft.apiKey.trim();
  return {
    id,
    adapter_type: draft.adapterType,
    display_name: draft.connectionName,
    endpoint: draft.endpoint.trim() || null,
    credentials: key ? toolCredentials(draft.adapterType, key) : null,
    options: {
      ...(draft.contact.trim() ? { contact: draft.contact.trim() } : {}),
      ...(draft.readerEndpoint.trim()
        ? { reader_endpoint: draft.readerEndpoint.trim() }
        : {}),
      ...(draft.estimatedCostPerCall !== undefined
        ? { estimated_cost_per_call: draft.estimatedCostPerCall }
        : {}),
    },
    rate_limits: {
      requests_per_minute: draft.requestsPerMinute,
      concurrency_limit: draft.concurrencyLimit,
    },
    cache_policy: {
      enabled: draft.cacheEnabled,
      ttl_seconds: Math.round(draft.cacheTtlHours * 3600),
      stale_if_error_seconds: Math.round(draft.staleIfErrorHours * 3600),
      retention_class: "cache",
    },
    attribution_requirements: "Preserve source title, URL, and access time.",
    privacy_notes: draft.privacyNotes.trim() || null,
  };
}

type ConnectionEdit = Pick<
  ConnectionDraft,
  | "endpoint"
  | "contact"
  | "readerEndpoint"
  | "requestsPerMinute"
  | "concurrencyLimit"
  | "cacheEnabled"
  | "cacheTtlHours"
  | "staleIfErrorHours"
> & { name: string };

/** Only what differs, so that renaming a connection does not send it back to testing. */
export function toolConnectionChanges(
  original: ToolConnection,
  edit: ConnectionEdit,
): Record<string, unknown> {
  const renamed =
    edit.name.trim() !== original.display_name
      ? { display_name: edit.name.trim() }
      : {};
  // The rest of an active connection is fixed, and rounding must not look like a change.
  if (original.lifecycle_state === "active") return renamed;
  const endpoint = edit.endpoint.trim() || null;
  const options: Record<string, unknown> = { ...original.options };
  for (const [key, value] of [
    ["contact", edit.contact.trim()],
    ["reader_endpoint", edit.readerEndpoint.trim()],
  ])
    if (value) options[key] = value;
    else delete options[key];
  const limits = {
    ...original.rate_limits,
    requests_per_minute: edit.requestsPerMinute,
    concurrency_limit: edit.concurrencyLimit,
  };
  const seconds = (hours: number, before: unknown) =>
    typeof before === "number" && before / 3600 === hours
      ? before
      : Math.round(hours * 3600);
  const cache = {
    ...original.cache_policy,
    enabled: edit.cacheEnabled,
    ttl_seconds: seconds(edit.cacheTtlHours, original.cache_policy.ttl_seconds),
    stale_if_error_seconds: seconds(
      edit.staleIfErrorHours,
      original.cache_policy.stale_if_error_seconds,
    ),
  };
  const differs = (
    before: Record<string, unknown>,
    after: Record<string, unknown>,
  ) =>
    Object.keys({ ...before, ...after }).some(
      (key) => before[key] !== after[key],
    );
  return {
    ...renamed,
    ...(endpoint !== original.endpoint ? { endpoint } : {}),
    ...(differs(original.options, options) ? { options } : {}),
    ...(differs(original.rate_limits, limits) ? { rate_limits: limits } : {}),
    ...(differs(original.cache_policy, cache) ? { cache_policy: cache } : {}),
  };
}

export function toolPolicyPayload(draft: PolicyDraft) {
  return {
    stable_key: draft.policyKey.trim(),
    display_name: draft.policyName.trim(),
    maximum_calls: draft.maximumCalls,
    maximum_wall_time_ms: draft.maximumSeconds * 1000,
    maximum_input_bytes: 64_000,
    maximum_output_bytes: 512_000,
    maximum_estimated_cost: draft.maximumCost ?? null,
    permitted_domains: draft.permittedDomains
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean),
    privacy_rules: {
      allow_sensitive_queries: draft.allowSensitiveQueries,
      allow_automatic_book_fallback_queries: draft.allowBookFallback,
      maximum_query_characters: draft.maximumQueryCharacters,
    },
    grants: draft.grants.map((grant) => ({
      tool_name: grant.tool_name,
      tool_connection_id: grant.tool_connection_id || null,
      execution_mode: grant.execution_mode,
      overrides: {},
    })),
  };
}

export function compatibleToolConnections(
  connections: ToolConnection[],
  toolName: string,
): ToolConnection[] {
  return connections.filter((connection) => {
    if (connection.lifecycle_state === "retired") return false;
    if (toolName === "books.lookup")
      return ["book_catalogues", "google_books", "open_library"].includes(
        connection.adapter_type,
      );
    if (toolName === "web.read")
      return connection.adapter_type === "jina_search_reader";
    if (toolName === "web.search")
      return ["jina_search_reader", "jina_search"].includes(
        connection.adapter_type,
      );
    return false;
  });
}
export function suggestedToolConnection(
  connections: ToolConnection[],
  toolName: string,
): string {
  const compatible = compatibleToolConnections(connections, toolName);
  return (
    compatible.find(
      (connection) =>
        connection.lifecycle_state === "active" &&
        connection.health_state === "healthy",
    )?.id ??
    compatible[0]?.id ??
    ""
  );
}
