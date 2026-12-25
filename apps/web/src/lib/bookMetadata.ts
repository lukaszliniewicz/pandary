import type { NodeDetail } from "$lib/api/types";
import { t } from "$lib/i18n";

export interface Candidate {
  title: string;
  subtitle: string | null;
  contributors: Array<{
    name: string;
    role: string;
    credited_as?: string | null;
  }>;
  publisher: string | null;
  publication_date: { raw: string; year: number | null } | null;
  identifiers: Array<{ scheme: string; value: string }>;
  languages: string[];
  page_count: number | null;
  description: string | null;
  subjects: string[];
  cover_url: string | null;
  evidence: {
    source: "google_books" | "open_library" | "web_research";
    source_record_id: string;
    source_url: string | null;
    retrieved_at: string;
  };
  match_score: number;
}

export interface Edition {
  id: string;
  version: number;
  title: string | null;
  subtitle: string | null;
  work_title: string | null;
  edition_statement: string | null;
  languages: unknown[];
  publisher: string | null;
  publication_date_text: string | null;
  page_count: number | null;
  physical_format: string | null;
  series: string | null;
  series_volume: string | null;
  description: string | null;
  subjects: unknown[];
  contributors: Array<{
    name: string;
    role: string;
    credited_as?: string | null;
  }>;
  identifiers: Array<{ scheme: string; value: string }>;
  cover_references: unknown[];
  metadata_state: string;
}

export interface LookupResult {
  candidates: Candidate[];
  issues: Array<{ provider: string; detail: string; retryable: boolean }>;
}
export interface EditionDraft {
  title: string;
  subtitle: string;
  publisher: string;
  publicationDate: string;
  pageCount: number | undefined;
  physicalFormat: string;
  series: string;
  description: string;
  subjects: string;
  contributors: string;
  identifiers: string;
  languages: string;
}
export function editionDraft(edition: Edition): EditionDraft {
  return {
    title: edition.title ?? "",
    subtitle: edition.subtitle ?? "",
    publisher: edition.publisher ?? "",
    publicationDate: edition.publication_date_text ?? "",
    pageCount: edition.page_count ?? undefined,
    physicalFormat: edition.physical_format ?? "",
    series: edition.series ?? "",
    description: edition.description ?? "",
    subjects: edition.subjects.map(String).join(", "),
    contributors: edition.contributors
      .map((person) => `${person.role} | ${person.name}`)
      .join("\n"),
    identifiers: edition.identifiers
      .map((identifier) => `${identifier.scheme} | ${identifier.value}`)
      .join("\n"),
    languages: edition.languages.map(String).join(", "),
  };
}
export function editionPatch(
  version: number,
  draft: EditionDraft,
  original?: Edition,
) {
  const contributors = roleValues(
    draft.contributors,
    t("Each contributor needs a type, a | separator, and a value."),
  ).map(([role, name]) => ({
    role,
    name,
    credited_as:
      original?.contributors.find(
        (person) => person.role === role && person.name === name,
      )?.credited_as ?? null,
  }));
  const identifiers = roleValues(
    draft.identifiers,
    t("Each identifier needs a type, a | separator, and a value."),
  ).map(([scheme, value]) => ({ scheme, value }));
  return {
    expected_version: version,
    title: draft.title.trim() || null,
    subtitle: draft.subtitle.trim() || null,
    publisher: draft.publisher.trim() || null,
    publication_date_text: draft.publicationDate.trim() || null,
    page_count: draft.pageCount || null,
    physical_format: draft.physicalFormat.trim() || null,
    series: draft.series.trim() || null,
    description: draft.description.trim() || null,
    subjects: draft.subjects
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean),
    ...(!original || draft.contributors !== editionDraft(original).contributors
      ? { contributors }
      : {}),
    ...(!original || draft.identifiers !== editionDraft(original).identifiers
      ? { identifiers }
      : {}),
    languages: draft.languages
      .split(",")
      .map((value) => value.trim())
      .filter(Boolean),
  };
}

function roleValues(value: string, message: string): Array<[string, string]> {
  return value
    .split("\n")
    .filter((line) => line.trim())
    .map((line) => {
      const separator = line.indexOf("|");
      const role = line.slice(0, separator).trim();
      const content = line.slice(separator + 1).trim();
      if (separator < 1 || !role || !content) throw new Error(message);
      return [role, content];
    });
}
export function editionCreate(candidate: Candidate, id: string) {
  return {
    id,
    work_id: null,
    work_title: candidate.title,
    title: candidate.title,
    subtitle: candidate.subtitle,
    edition_statement: null,
    languages: candidate.languages,
    publisher: candidate.publisher,
    imprint: null,
    publication_date_text: candidate.publication_date?.raw ?? null,
    publication_date: null,
    page_count: candidate.page_count,
    physical_format: null,
    dimensions: {},
    series: null,
    series_volume: null,
    description: candidate.description,
    subjects: candidate.subjects,
    classifications: {},
    cover_references: candidate.cover_url
      ? [{ url: candidate.cover_url, source: candidate.evidence.source }]
      : [],
    contributors: candidate.contributors.map((person) => ({
      ...person,
      credited_as: null,
    })),
    identifiers: candidate.identifiers,
    source_kind: candidate.evidence.source,
  };
}
export function bookLookup(isbn: string, title: string, author: string) {
  const arguments_ = {
    isbn: isbn.trim() || null,
    title: isbn.trim() ? null : title.trim(),
    author: author.trim() || null,
    limit: 12,
  };
  const params = new URLSearchParams({ limit: "12" });
  if (arguments_.isbn) params.set("isbn", arguments_.isbn);
  else params.set("title", arguments_.title ?? "");
  if (arguments_.author) params.set("author", arguments_.author);
  return { arguments: arguments_, query: params.toString() };
}
export function bookEvidenceLink(
  value: string | null,
): { protocol: "http:" | "https:"; target: string } | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    if (url.protocol !== "http:" && url.protocol !== "https:") return null;
    return {
      protocol: url.protocol,
      target: url.href.slice(url.protocol.length),
    };
  } catch {
    return null;
  }
}
export type PendingBookAttachment = {
  candidate: Candidate;
  id: string;
  edition: Edition | null;
  nodeId: NodeDetail["id"];
  nodeVersion: number;
  copyName: string;
};
