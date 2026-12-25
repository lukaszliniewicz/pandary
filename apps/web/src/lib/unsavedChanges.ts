import { afterNavigate, beforeNavigate, goto } from "$app/navigation";
import type { ResolvedPathname } from "$app/types";
import type { Navigation } from "@sveltejs/kit";

import { confirmDiscard } from "$lib/confirm.svelte";

// Shared by every guard on the page, so one answer covers all of them.
let asking = false;
let allowed = false;
let releaseTimer: ReturnType<typeof setTimeout> | undefined;

/**
 * Lets the next navigation through without asking, for a page that has just
 * made its own edits pointless (the record was deleted, say).
 */
export function allowNextNavigation(): void {
  allowed = true;
  clearTimeout(releaseTimer);
  // If that navigation never completes, the guards come back on by themselves.
  releaseTimer = setTimeout(() => (allowed = false), 2000);
}

function staysOnSamePage({ from, to }: Navigation): boolean {
  // A query change on the same route and parameters (another document
  // revision, say) keeps the page mounted, and its edits with it.
  return (
    !!from &&
    !!to &&
    from.route.id === to.route.id &&
    JSON.stringify(from.params) === JSON.stringify(to.params)
  );
}

/**
 * Asks before a navigation throws away unsaved edits. Call it while a component
 * initialises. Leaving the site or reloading gets the browser's own prompt; a
 * navigation inside the app gets the in-app one and continues if confirmed.
 */
export function guardUnsavedChanges(
  isDirty: () => boolean,
  consequence?: string,
): void {
  beforeNavigate((navigation) => {
    if (allowed || !isDirty()) return;
    if (!navigation.willUnload && staysOnSamePage(navigation)) return;
    navigation.cancel();
    // For an unload, cancel() is what raises the browser's prompt.
    if (navigation.willUnload || !navigation.to || asking) return;
    const { to, type, delta } = navigation;
    asking = true;
    void confirmDiscard(consequence).then((discard) => {
      asking = false;
      if (!discard) return;
      allowNextNavigation();
      if (type === "popstate" && delta) history.go(delta);
      // The router produced this address, base path included.
      else
        void goto(
          `${to.url.pathname}${to.url.search}${to.url.hash}` as ResolvedPathname,
        );
    });
  });
  afterNavigate(() => {
    allowed = false;
    clearTimeout(releaseTimer);
  });
}
