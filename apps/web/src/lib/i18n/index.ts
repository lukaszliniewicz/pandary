import { i18n, type Messages } from "@lingui/core";
import { compileMessage } from "@lingui/message-utils/compileMessage";

// `vite build --mode marked` and `vitest --mode marked` wrap every message in an
// invisible character, so a test can find text that never went through t().
const MARK = import.meta.env.MODE === "marked" ? "\uFEFF" : "";

/**
 * The languages Pandary speaks, each under its own name. To add one, add it here
 * and in lingui.config.ts, then run `pnpm i18n:extract`.
 */
export const LANGUAGES = { en: "English", pl: "Polski" } as const;
export type Language = keyof typeof LANGUAGES;

const catalogues = import.meta.glob<{ messages: Messages }>(
  "/src/locales/*.po",
);
const STORAGE_KEY = "pandary-language";

type Values = Record<string, unknown>;

/** The language chosen in this browser, or null while it follows the browser. */
export function chosenLanguage(): Language | null {
  const stored = localStorage.getItem(STORAGE_KEY);
  return stored && stored in LANGUAGES ? (stored as Language) : null;
}

/** The first language the browser asks for that Pandary has, else English. */
function preferredLanguage(): Language {
  for (const tag of navigator.languages ?? []) {
    const base = tag.toLowerCase().split("-")[0]!;
    if (base in LANGUAGES) return base as Language;
  }
  return "en";
}

/**
 * The locale for dates and numbers. It keeps the reader's own region where the
 * browser has one for this language, so en-GB does not turn into en-US.
 */
function regionFor(language: string): string {
  const tags = globalThis.navigator?.languages ?? [];
  return (
    tags.find((tag) => tag.toLowerCase().split("-")[0] === language) ??
    (language === "en" ? "en-GB" : language)
  );
}

/** Loads the language before the first page is imported; see hooks.client.ts. */
export async function startLanguage(): Promise<void> {
  const language = chosenLanguage() ?? preferredLanguage();
  if (language !== "en") {
    const { messages } = await catalogues[`/src/locales/${language}.po`]!();
    i18n.load(language, messages);
    i18n.activate(language, regionFor(language));
  }
  document.documentElement.lang = language;
}

/** Remembers a language, or follows the browser again, and reloads the page. */
export function chooseLanguage(language: Language | null): void {
  if (language) localStorage.setItem(STORAGE_KEY, language);
  else localStorage.removeItem(STORAGE_KEY);
  location.reload();
}

/** The locale to format dates, numbers and lists in, and to sort names by. */
export function locale(): string {
  return i18n.locales as string;
}

/** "Home, Shed and Attic", as the language joins a list. */
export function listed(names: string[]): string {
  return new Intl.ListFormat(locale(), { type: "conjunction" }).format(names);
}

/**
 * Text for people, in their language. The English text is the key, so it has to be
 * written out in the call: `pnpm i18n:extract` collects it from there.
 *
 *     t("Save")
 *     t("Move “{title}” to Trash?", { title })
 *     t("{count, plural, one {# photo} other {# photos}}", { count })
 */
export function t(message: string, values?: Values): string {
  return MARK + i18n._(message, values) + MARK;
}

/**
 * The same, for a word that needs telling apart from an identical one:
 * `tc("verb", "Open")` and `tc("state", "Open")` are translated separately.
 */
export function tc(context: string, message: string, values?: Values): string {
  const prefix = `${context}|`;
  const text = i18n._(prefix + message, values, { message });
  // A text without a translation comes back with its context in front.
  return (
    MARK + (text.startsWith(prefix) ? text.slice(prefix.length) : text) + MARK
  );
}

export type RichPart = string | { tag: string; text: string };

const LESS_THAN = "\uE000";
const TAGGED = /<(\w+)>(.*?)<\/\1>/gs;

/**
 * A sentence with marked-up words in it, for the Rich component:
 * `rich("Choose <b>Export</b> in <link>Find</link>.")`. A value never counts as
 * markup, whatever it contains.
 */
export function rich(message: string, values: Values = {}): RichPart[] {
  const safe = Object.fromEntries(
    Object.entries(values).map(([name, value]) => [
      name,
      typeof value === "string" ? value.replaceAll("<", LESS_THAN) : value,
    ]),
  );
  const text = t(message, safe);
  const plain = (part: string) => part.replaceAll(LESS_THAN, "<");
  const parts: RichPart[] = [];
  let end = 0;
  for (const match of text.matchAll(TAGGED)) {
    if (match.index > end) parts.push(plain(text.slice(end, match.index)));
    parts.push({ tag: match[1]!, text: plain(match[2]!) });
    end = match.index + match[0].length;
  }
  if (end < text.length) parts.push(plain(text.slice(end)));
  return parts;
}

// English needs no catalogue: every message is its own English text. The compiler
// turns it into something Lingui can fill in, plurals included.
const compiled = new Map<string, ReturnType<typeof compileMessage>>();
i18n.setMessagesCompiler((message) => {
  let ready = compiled.get(message);
  if (ready === undefined) {
    ready = compileMessage(message);
    compiled.set(message, ready);
  }
  return ready;
});
i18n.load("en", {});
i18n.activate("en", regionFor("en"));
