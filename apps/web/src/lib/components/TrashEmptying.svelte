<!-- How the Trash gets emptied: by hand, by itself, and how far it has got. -->
<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import { onMount } from "svelte";
  import { failureReason } from "$lib/components/LoadError.svelte";
  import {
    erasureProgress,
    saveTrashSettings,
    trashSettings,
    type ErasureProgress,
    type TrashSettings,
  } from "$lib/erasure";
  import { notify } from "$lib/stores/toasts";
  import { t } from "$lib/i18n";

  interface Props {
    /** Owners and administrators decide; everybody can see what happens. */
    manage: boolean;
    /** Called when a running deletion has ended. */
    onfinished: () => void;
    running?: boolean;
  }

  let { manage, onfinished, running = $bindable(false) }: Props = $props();
  const POLL_MILLIS = 2_000;

  let settings = $state<TrashSettings | null>(null);
  let progress = $state<ErasureProgress | null>(null);
  let saving = $state(false);
  let timer: ReturnType<typeof setTimeout> | undefined;
  let stopped = false;

  onMount(() => {
    void trashSettings().then(
      (value) => (settings = value),
      () => undefined,
    );
    void follow();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  });

  /** Watches a deletion of the whole Trash until it has ended. */
  export async function follow(): Promise<void> {
    if (!manage) return;
    clearTimeout(timer);
    const before = progress;
    try {
      progress = await erasureProgress();
    } catch {
      // Reading the progress failed, which says nothing about the deletion.
    }
    if (stopped) return;
    running = progress !== null && progress.state !== "failed";
    if (running) timer = setTimeout(() => void follow(), POLL_MILLIS);
    else if (before) onfinished();
  }

  async function change(event: Event): Promise<void> {
    const box = event.currentTarget as HTMLInputElement;
    saving = true;
    try {
      settings = await saveTrashSettings(box.checked);
      notify(
        settings.auto_empty
          ? t("Trash is now emptied automatically.")
          : t("Trash is no longer emptied automatically."),
        "positive",
      );
    } catch (reason) {
      box.checked = settings?.auto_empty ?? false;
      notify(
        t("This was not saved. {reason}", { reason: failureReason(reason) }),
        "danger",
      );
    } finally {
      saving = false;
    }
  }
</script>

{#if progress}
  <section class="card progress" role="status">
    {#if progress.state === "failed"}
      <p>
        {t(
          "Emptying Trash stopped after {done, number} of {total, plural, one {# record} other {# records}}. What is left is still here. You can start it again.",
          { done: progress.done, total: progress.total },
        )}
      </p>
    {:else}
      <p>
        <LoaderCircle class="spin" size={16} />
        {t(
          "Deleting: {done, number} of {total, plural, one {# record} other {# records}}",
          { done: progress.done, total: progress.total },
        )}
      </p>
      <progress
        max={progress.total || 1}
        value={progress.done}
        aria-label={t("Records deleted")}
      ></progress>
    {/if}
  </section>
{/if}

{#if settings}
  <section class="card automatic">
    {#if manage}
      <label>
        <input
          type="checkbox"
          checked={settings.auto_empty}
          disabled={saving}
          onchange={change}
        />
        <span
          >{t(
            "Delete permanently after {graceDays, plural, one {# day} other {# days}}",
            { graceDays: settings.grace_days },
          )}<small
            >{t(
              "When this is off, records stay here until somebody deletes them. They can be restored for {graceDays, plural, one {# day} other {# days}} either way.",
              { graceDays: settings.grace_days },
            )}</small
          ></span
        >
      </label>
    {:else}
      <p>
        {settings.auto_empty
          ? t(
              "Records are deleted permanently {graceDays, plural, one {# day} other {# days}} after they came here.",
              { graceDays: settings.grace_days },
            )
          : t(
              "Records can be restored for {graceDays, plural, one {# day} other {# days}}. An administrator can delete them permanently.",
              { graceDays: settings.grace_days },
            )}
      </p>
    {/if}
  </section>
{/if}

<style>
  section {
    padding: 0.9rem 1.2rem;
    margin-bottom: 1rem;
    font-size: 0.88rem;
  }
  p {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin: 0;
  }
  .progress {
    display: grid;
    gap: 0.6rem;
  }
  progress {
    width: 100%;
    height: 0.4rem;
    overflow: hidden;
    appearance: none;
    border: 0;
    border-radius: 999px;
    background: var(--line);
  }
  progress::-webkit-progress-bar {
    background: var(--line);
  }
  progress::-webkit-progress-value {
    background: var(--accent);
  }
  progress::-moz-progress-bar {
    background: var(--accent);
  }
  label {
    display: flex;
    align-items: flex-start;
    gap: 0.6rem;
    cursor: pointer;
  }
  input {
    margin-top: 0.2rem;
    accent-color: var(--accent);
  }
  small {
    display: block;
    margin-top: 0.15rem;
    color: var(--muted);
    font-size: 0.78rem;
    line-height: 1.45;
  }
</style>
