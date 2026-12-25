import type { ActivityEvent, Job, OperationalLogEntry } from "$lib/api/types";
import { t } from "$lib/i18n";

export interface ActivityLogEntry {
  id: string;
  level: "info" | "warning" | "error";
  component: string;
  summary: string;
  detail: Record<string, unknown>;
  occurredAt: string;
  subject: string;
}
export function jobCounts(jobs: Job[]) {
  const active = jobs.filter((job) =>
    [
      "pending",
      "queued",
      "runnable",
      "running",
      "processing",
      "dispatching",
      "retry_wait",
      "waiting_external",
    ].includes(job.state),
  ).length;

  const failed = jobs.filter((job) =>
    [
      "failed",
      "partial",
      "dead",
      "failed_permanent",
      "partially_succeeded",
      "dead_letter",
      "retry_wait",
    ].includes(job.state),
  ).length;

  const completed = jobs.filter((job) =>
    ["completed", "succeeded", "needs_review"].includes(job.state),
  ).length;

  return { active, failed, completed };
}
export function activityLogEntries(
  jobs: Job[],
  events: ActivityEvent[],
  operationalLogs: OperationalLogEntry[],
): ActivityLogEntry[] {
  const requestLogs: ActivityLogEntry[] = operationalLogs.map((entry) => {
    const requestId = entry.detail.request_id;
    return {
      id: `operational:${entry.sequence}`,
      level: entry.level,
      component: entry.component,
      summary: entry.summary,
      detail: entry.detail,
      occurredAt: entry.occurred_at,
      subject:
        typeof requestId === "string"
          ? t("request · {requestId}", { requestId: requestId.slice(0, 12) })
          : t("current API process"),
    };
  });
  const auditLogs: ActivityLogEntry[] = events.map((event) => {
    const failed =
      event.detail.success === false || event.action.includes("failed");
    const warning =
      !failed &&
      (event.action.includes("review") || event.action.includes("retired"));
    const message = event.detail.message;
    return {
      id: `audit:${event.id}`,
      level: failed ? "error" : warning ? "warning" : "info",
      component: event.action.split(".")[0] || t("application"),
      summary:
        typeof message === "string"
          ? message
          : event.action.replaceAll(".", " · ").replaceAll("_", " "),
      detail: event.detail,
      occurredAt: event.occurred_at,
      subject: `${event.subject_type}${event.subject_id ? ` · ${event.subject_id.slice(0, 8)}` : ""}`,
    };
  });
  const jobLogs: ActivityLogEntry[] = jobs
    .filter((job) => job.failure_code || job.failure_detail)
    .map((job) => ({
      id: `job:${job.record_type}:${job.id}`,
      level: ["failed", "dead", "failed_permanent", "dead_letter"].includes(
        job.state,
      )
        ? "error"
        : "warning",
      component: job.kind.split(".")[0] || "worker",
      summary:
        job.failure_detail ||
        job.failure_code ||
        t("{kind} needs attention", { kind: job.kind }),
      detail: {
        state: job.state,
        kind: job.kind,
        failure_code: job.failure_code,
        failure_detail: job.failure_detail,
        subject_type: job.subject_type,
        subject_id: job.subject_id,
      },
      occurredAt: job.created_at,
      subject: `${job.subject_type} · ${job.subject_id.slice(0, 8)}`,
    }));
  return [...requestLogs, ...auditLogs, ...jobLogs].sort(
    (left, right) =>
      new Date(right.occurredAt).getTime() -
      new Date(left.occurredAt).getTime(),
  );
}
export function activityLogComponents(entries: ActivityLogEntry[]): string[] {
  return [...new Set(entries.map((entry) => entry.component))].sort();
}
export function filterActivityLogs(
  entries: ActivityLogEntry[],
  filters: { level: string; component: string; search: string },
): ActivityLogEntry[] {
  const needle = filters.search.trim().toLocaleLowerCase();
  return entries.filter((entry) => {
    if (filters.level && entry.level !== filters.level) return false;
    if (filters.component && entry.component !== filters.component)
      return false;
    return (
      !needle ||
      `${entry.summary} ${entry.component} ${entry.subject} ${JSON.stringify(entry.detail)}`
        .toLocaleLowerCase()
        .includes(needle)
    );
  });
}
export function jobIdentity(job: Pick<Job, "id" | "record_type">): string {
  return `${job.record_type}:${job.id}`;
}
export interface ActivityAction {
  readonly id: string;
  readonly recordType: Job["record_type"];
  readonly action: "retry" | "cancel";
  readonly operationId: string;
  readonly reason: string;
  readonly priorGeneration: number | null;
}
export function activityActionFor(
  job: Job,
  action: ActivityAction["action"],
  operationId: string,
): ActivityAction {
  return Object.freeze({
    id: job.id,
    recordType: job.record_type,
    action,
    operationId,
    reason: "Cancelled from the activity ledger",
    priorGeneration: job.retry_generation,
  });
}
export function activityActionPath(packet: ActivityAction): string {
  return `/${packet.recordType === "processing_run" ? "processing-runs" : "jobs"}/${packet.id}/${packet.action}`;
}
export function isActivityReceipt(
  value: unknown,
  packet: ActivityAction,
): boolean {
  if (!value || typeof value !== "object") return false;
  const receipt = value as Record<string, unknown>;
  if (packet.action === "cancel")
    return (
      receipt.run_id === packet.id &&
      (receipt.state === "requested" || receipt.state === "cancelled") &&
      typeof receipt.requested_at === "string" &&
      Number.isFinite(Date.parse(receipt.requested_at))
    );
  if (receipt.id !== packet.id) return false;
  if (packet.recordType === "outbox_event")
    return (
      receipt.record_type === "outbox_event" &&
      receipt.state === "pending" &&
      typeof receipt.retry_generation === "number" &&
      Number.isInteger(receipt.retry_generation) &&
      receipt.retry_generation > 0 &&
      (packet.priorGeneration === null ||
        receipt.retry_generation === packet.priorGeneration + 1)
    );
  const manifest = receipt.input_manifest;
  if (!manifest || typeof manifest !== "object" || receipt.state !== "runnable")
    return false;
  const generation = (manifest as Record<string, unknown>).retry_generation;
  return (
    typeof generation === "number" &&
    Number.isInteger(generation) &&
    generation > 0
  );
}

export function appendActivityEvents(
  current: ActivityEvent[],
  incoming: ActivityEvent[],
): ActivityEvent[] {
  const seen = new Set(current.map((event) => event.id));
  return [
    ...current,
    ...incoming.filter((event) => {
      if (seen.has(event.id)) return false;
      seen.add(event.id);
      return true;
    }),
  ];
}
