<!-- The page around the forms for somebody who is not signed in. -->
<script lang="ts">
  import { resolve } from "$app/paths";
  import Boxes from "@lucide/svelte/icons/boxes";
  import Languages from "@lucide/svelte/icons/languages";
  import Sparkles from "@lucide/svelte/icons/sparkles";
  import type { Snippet } from "svelte";
  import BrandMark from "$lib/components/BrandMark.svelte";
  import LanguageChooser from "$lib/components/LanguageChooser.svelte";
  import { t } from "$lib/i18n";

  const { children }: { children: Snippet } = $props();
</script>

<main class="auth-canvas">
  <section class="auth-intro">
    <a class="auth-brand" href={resolve("/")} aria-label={t("Pandary home")}>
      <BrandMark />
      <span
        ><strong>Pandary</strong><small>{t("Things, findable.")}</small></span
      >
    </a>
    <div class="auth-message">
      <h1>{t("Put it somewhere.")}<br />{t("Find it later.")}</h1>
      <p>
        {t(
          "Photograph it, say what you know, and move on. Pandary keeps rough captures useful while classification, research, and tidying happen in the background.",
        )}
      </p>
    </div>
    <div class="auth-principles">
      <span
        ><Boxes size={18} />
        {t("Any room, box, shelf, drawer—or nowhere more precise.")}</span
      >
      <span
        ><Sparkles size={18} /> {t("AI proposes. You stay in control.")}</span
      >
    </div>
  </section>

  <section class="auth-panel">
    {@render children()}
    <div class="auth-language">
      <Languages size={16} aria-hidden="true" />
      <LanguageChooser />
    </div>
  </section>
</main>

<style>
  .auth-canvas {
    display: grid;
    min-height: 100vh;
    grid-template-columns: minmax(0, 1.1fr) minmax(24rem, 0.9fr);
  }
  .auth-intro {
    display: flex;
    min-height: 100vh;
    flex-direction: column;
    padding: clamp(2rem, 5vw, 5rem);
    background: var(--paper);
    border-right: 1px solid var(--line);
  }
  .auth-brand {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    width: fit-content;
  }
  .auth-brand > span:last-child {
    display: grid;
  }
  .auth-brand strong {
    font-size: 1rem;
  }
  .auth-brand small {
    color: var(--muted);
    font-size: 0.72rem;
  }
  .auth-message {
    max-width: 43rem;
    margin: auto 0;
  }
  .auth-message h1 {
    font-size: clamp(3rem, 7vw, 6.5rem);
    line-height: 0.9;
  }
  .auth-message > p:last-child {
    max-width: 37rem;
    margin: 1.5rem 0 0;
    color: var(--muted);
    font-size: 1.05rem;
  }
  .auth-principles {
    display: flex;
    flex-wrap: wrap;
    gap: 1rem 2rem;
    color: var(--muted);
    font-size: 0.8rem;
  }
  .auth-principles span {
    display: inline-flex;
    align-items: center;
    gap: 0.5rem;
  }
  .auth-panel {
    display: grid;
    min-height: 100vh;
    grid-template-rows: 1fr auto;
    padding: 1.5rem;
    place-items: center;
  }
  .auth-language {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin-top: 1.5rem;
    color: var(--muted);
  }
  .auth-panel :global(.auth-card) {
    display: grid;
    width: min(100%, 29rem);
    gap: 1rem;
    padding: clamp(1.4rem, 4vw, 2.2rem);
  }
  .auth-panel :global(.auth-card h2),
  .auth-panel :global(.auth-card p) {
    margin: 0;
  }
  .auth-panel :global(.auth-icon) {
    display: grid;
    width: 2.8rem;
    height: 2.8rem;
    place-items: center;
    border-radius: 0.8rem;
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .auth-panel :global(.auth-submit) {
    width: 100%;
    margin-top: 0.2rem;
  }
  .auth-panel :global(.auth-switch),
  .auth-panel :global(.auth-help) {
    color: var(--muted);
    font-size: 0.72rem;
    text-align: center;
  }
  .auth-panel :global(.auth-help) {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 0.35rem;
  }
  .auth-panel :global(.auth-help:hover) {
    color: var(--accent-ink);
  }
  @media (max-width: 850px) {
    .auth-canvas {
      grid-template-columns: minmax(0, 1fr);
      grid-template-rows: auto 1fr;
      min-height: 100dvh;
    }
    .auth-intro {
      min-height: auto;
      padding: 1.4rem clamp(1.1rem, 5vw, 2.5rem);
      border: 0;
      border-bottom: 1px solid var(--line);
    }
    .auth-message {
      margin: 2.5rem 0 1.5rem;
    }
    .auth-message h1 {
      font-size: clamp(2.4rem, 8vw, 3.6rem);
    }
    .auth-principles {
      display: none;
    }
    .auth-panel {
      min-height: auto;
      padding: 1.5rem clamp(1.1rem, 5vw, 2.5rem) 2.5rem;
      place-items: start center;
    }
  }
  /* On a phone the form is the page: no card, no hero, nothing to scroll past. */
  @media (max-width: 560px) {
    .auth-intro {
      padding: 1rem 1.1rem 0;
      border: 0;
      background: transparent;
    }
    .auth-message {
      margin: 1.6rem 0 0;
    }
    .auth-message h1 {
      font-size: 1.85rem;
      line-height: 1;
    }
    .auth-message > p:last-child {
      display: none;
    }
    .auth-panel {
      padding: 1.4rem 1.1rem calc(1.5rem + env(safe-area-inset-bottom));
      place-items: start stretch;
    }
    .auth-panel :global(.auth-card) {
      width: 100%;
      padding: 0;
      border: 0;
      background: transparent;
      box-shadow: none;
    }
    .auth-panel :global(.auth-card > .auth-icon) {
      display: none;
    }
    /* At least 16px, so iOS does not zoom into the field on focus. */
    .auth-panel :global(.auth-card .input) {
      min-height: 3rem;
      font-size: 1rem;
    }
    .auth-panel :global(.auth-submit) {
      min-height: 3rem;
      font-size: 1rem;
    }
  }
</style>
