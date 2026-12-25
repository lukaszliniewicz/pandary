<script lang="ts">
  import RotateCcw from "@lucide/svelte/icons/rotate-ccw";
  import { loadTurnstile, type Turnstile } from "$lib/humanVerification";
  import { t } from "$lib/i18n";

  interface Props {
    siteKey: string;
    action?: string | null;
    ontoken: (token: string | null) => void;
  }

  const { siteKey, action = null, ontoken }: Props = $props();

  let failed = $state(false);
  let attempt = $state(0);
  let widget = $state<HTMLDivElement>();

  // Cloudflare renders its own widget into this element and hands back a token.
  $effect(() => {
    if (!widget) return;
    void attempt;
    const container = widget;
    let turnstile: Turnstile | null = null;
    let widgetId: string | null = null;
    let cancelled = false;
    failed = false;
    ontoken(null);
    loadTurnstile()
      .then((loaded) => {
        if (cancelled) return;
        turnstile = loaded;
        widgetId = loaded.render(container, {
          sitekey: siteKey,
          action: action ?? undefined,
          theme:
            document.documentElement.dataset.theme === "dark"
              ? "dark"
              : "light",
          // The flexible widget needs 300px; narrow phones get the compact one.
          size: container.clientWidth >= 300 ? "flexible" : "compact",
          callback: (token) => {
            failed = false;
            ontoken(token);
          },
          "expired-callback": () => ontoken(null),
          "error-callback": () => {
            failed = true;
            ontoken(null);
          },
        });
      })
      .catch(() => {
        if (!cancelled) failed = true;
      });
    return () => {
      cancelled = true;
      if (turnstile && widgetId) turnstile.remove(widgetId);
    };
  });

  function retry(): void {
    attempt += 1;
  }
</script>

<div class="human-check" class:failed>
  <div class="turnstile" bind:this={widget}></div>
  <p class="human-check-status" role="status" aria-live="polite">
    {#if failed}
      <span>
        {t(
          "The check could not load. A content blocker or a lost connection can stop it.",
        )}
      </span>
      <button class="button small" type="button" onclick={retry}>
        <RotateCcw size={15} />
        {t("Try again")}
      </button>
    {:else}
      <span
        >{t("Cloudflare checks that this sign-in comes from a person.")}</span
      >
    {/if}
  </p>
</div>

<style>
  .human-check {
    min-width: 0;
    display: grid;
    gap: 0.6rem;
    padding: 0.8rem;
    border: 1px solid var(--line);
    border-radius: 0.72rem;
    background: var(--raised);
  }
  .human-check.failed {
    border-color: color-mix(in srgb, var(--warning) 35%, var(--line));
    background: var(--warning-wash);
  }
  .human-check-status {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-start;
    gap: 0.45rem 0.6rem;
    margin: 0;
    color: var(--muted);
    font-size: 0.78rem;
    line-height: 1.4;
  }
  .human-check-status > span {
    flex: 1 1 12rem;
  }
  .failed .human-check-status {
    color: var(--ink);
  }
</style>
