import type { ClientInit } from "@sveltejs/kit";
import { startLanguage } from "$lib/i18n";

// SvelteKit waits for this before it imports any page, so text that a module sets
// up while loading is already in the right language.
export const init: ClientInit = startLanguage;
