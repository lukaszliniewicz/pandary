import { api } from "$lib/api/client";
import { listed, t } from "$lib/i18n";

export type NotificationFormat = "ntfy" | "gotify" | "json";
export type NotificationEvent =
  "due" | "low_stock" | "review" | "processing_failed" | "print_failed";

/** What the form offers: a kind of webhook, or email. */
export type NotificationService = NotificationFormat | "email";

export interface NotificationChannel {
  id: string;
  kind: "webhook" | "email";
  /** Null for email, as is the address: it goes to the account's own. */
  format: NotificationFormat | null;
  display_name: string;
  endpoint: string | null;
  credential_present: boolean;
  events: NotificationEvent[];
  enabled: boolean;
  send_hour: number;
  time_zone: string;
  version: number;
  last_success_at: string | null;
  last_error: string | null;
  last_error_at: string | null;
}

export interface NotificationOptions {
  email_available: boolean;
  email_address: string;
}

interface NotificationTest {
  success: boolean;
  detail: string;
  status_code: number | null;
}

/**
 * What the form holds. An empty token leaves the stored one as it is, or removes
 * it when the service or its address changes: a token only ever goes where it was
 * entered for.
 */
export interface ChannelDraft {
  service: NotificationService;
  display_name: string;
  endpoint: string;
  token: string;
  events: NotificationEvent[];
  enabled: boolean;
  send_hour: number;
  time_zone: string;
}

export const MAX_CHANNELS = 5;

export const EMAIL_LABEL = t("Email");

export const formats: Record<
  NotificationFormat,
  {
    label: string;
    address: string;
    placeholder: string;
    help: string;
    token: string;
    tokenRequired: boolean;
  }
> = {
  ntfy: {
    label: "ntfy",
    address: t("Address of the topic"),
    placeholder: "https://ntfy.sh/your-topic",
    help: t(
      "On a public server anyone who knows the topic can read it, so choose a name nobody can guess.",
    ),
    token: t("Access token (optional)"),
    tokenRequired: false,
  },
  gotify: {
    label: "Gotify",
    address: t("Address of the server"),
    placeholder: "https://gotify.example.org",
    help: t("Create an application in Gotify and enter its token below."),
    token: t("Application token"),
    tokenRequired: true,
  },
  json: {
    label: t("Another service"),
    address: t("Address"),
    placeholder: "https://example.org/hooks/pandary",
    help: t(
      "Pandary sends JSON to this address. This suits Home Assistant, n8n or a script of your own.",
    ),
    token: t("Bearer token (optional)"),
    tokenRequired: false,
  },
};

export const events: Record<
  NotificationEvent,
  { label: string; short: string; help: string }
> = {
  due: {
    label: t("Something is due"),
    short: t("due dates"),
    help: t(
      "Once a day, for the next seven days. Overdue things are repeated on Mondays.",
    ),
  },
  low_stock: {
    label: t("Something runs low"),
    short: t("running low"),
    help: t(
      "Once a day, for things that fell below the number you want to keep.",
    ),
  },
  review: {
    label: t("Suggestions wait for review"),
    short: t("review"),
    help: t("At most once an hour."),
  },
  processing_failed: {
    label: t("A photo could not be processed"),
    short: t("failed processing"),
    help: "",
  },
  print_failed: {
    label: t("A label did not print"),
    short: t("failed labels"),
    help: "",
  },
};

export function browserTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
}

function serviceOf(channel: NotificationChannel): NotificationService {
  return channel.format ?? "email";
}

export function newDraft(service: NotificationService): ChannelDraft {
  return {
    service,
    display_name: "",
    endpoint: "",
    token: "",
    events: ["due", "low_stock", "review", "processing_failed", "print_failed"],
    enabled: true,
    send_hour: 8,
    time_zone: browserTimeZone(),
  };
}

export function draftFrom(channel: NotificationChannel): ChannelDraft {
  return {
    service: serviceOf(channel),
    display_name: channel.display_name,
    endpoint: channel.endpoint ?? "",
    token: "",
    events: [...channel.events],
    enabled: channel.enabled,
    send_hour: channel.send_hour,
    time_zone: channel.time_zone,
  };
}

export function hourLabel(hour: number): string {
  return `${String(hour).padStart(2, "0")}:00`;
}

/** `https://host` and `https://host/` are the same address. */
function canonicalAddress(value: string): string {
  try {
    return new URL(value.trim()).href;
  } catch {
    return value.trim();
  }
}

/** "Due dates at 08:00, review and failed labels" */
export function eventSummary(channel: NotificationChannel): string {
  const names = (Object.keys(events) as NotificationEvent[])
    .filter((event) => channel.events.includes(event))
    .map((event) =>
      event === "due"
        ? t("due dates at {time}", {
            time: hourLabel(channel.send_hour),
          })
        : events[event].short,
    );
  const text = names.length > 1 ? listed(names) : (names[0] ?? "");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function channelOptions(): Promise<NotificationOptions> {
  return api<NotificationOptions>("/notification-channels/options");
}

export function listChannels(): Promise<NotificationChannel[]> {
  return api<NotificationChannel[]>("/notification-channels");
}

export function destinationChanges(
  draft: ChannelDraft,
  existing: NotificationChannel | null,
): boolean {
  return (
    existing !== null &&
    existing.kind === "webhook" &&
    (canonicalAddress(draft.endpoint) !==
      canonicalAddress(existing.endpoint ?? "") ||
      draft.service !== existing.format)
  );
}

function payload(
  draft: ChannelDraft,
  existing: NotificationChannel | null,
): Record<string, unknown> {
  const { token, service, endpoint, ...rest } = draft;
  const common = { ...rest, display_name: draft.display_name.trim() };
  if (service === "email")
    return existing ? common : { ...common, kind: "email" };
  const forget =
    existing?.credential_present && destinationChanges(draft, existing);
  return {
    ...common,
    format: service,
    endpoint: endpoint.trim(),
    ...(token.trim() ? { token: token.trim() } : forget ? { token: null } : {}),
  };
}

export function saveChannel(
  draft: ChannelDraft,
  existing: NotificationChannel | null,
): Promise<NotificationChannel> {
  return existing
    ? api<NotificationChannel>(`/notification-channels/${existing.id}`, {
        method: "PATCH",
        json: {
          expected_version: existing.version,
          ...payload(draft, existing),
        },
      })
    : api<NotificationChannel>("/notification-channels", {
        method: "POST",
        json: payload(draft, existing),
      });
}

export function deleteChannel(id: string): Promise<void> {
  return api<void>(`/notification-channels/${id}`, { method: "DELETE" });
}

export function testChannel(id: string): Promise<NotificationTest> {
  return api<NotificationTest>(`/notification-channels/${id}/test`, {
    method: "POST",
  });
}
