<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Plus from "@lucide/svelte/icons/plus";
  import Send from "@lucide/svelte/icons/send";
  import Trash2 from "@lucide/svelte/icons/trash-2";
  import { onMount } from "svelte";
  import LoadError, { failureReason } from "$lib/components/LoadError.svelte";
  import NotificationChannelEditor from "$lib/components/NotificationChannelEditor.svelte";
  import { confirmAction } from "$lib/confirm.svelte";
  import {
    channelOptions,
    deleteChannel,
    eventSummary,
    listChannels,
    MAX_CHANNELS,
    testChannel,
    type NotificationChannel,
    type NotificationOptions,
  } from "$lib/notificationChannels";
  import { notify } from "$lib/stores/toasts";
  import { locale, t } from "$lib/i18n";

  let channels = $state<NotificationChannel[] | null>(null);
  let options = $state<NotificationOptions | null>(null);
  let failure = $state("");
  let busyId = $state("");
  let editing = $state<{ channel: NotificationChannel | null } | null>(null);

  // One email channel is enough: it always goes to the account's own address.
  const emailAddress = $derived(
    options?.email_available &&
      !channels?.some((channel) => channel.kind === "email")
      ? options.email_address
      : null,
  );

  onMount(load);

  async function load(): Promise<void> {
    try {
      [channels, options] = await Promise.all([
        listChannels(),
        channelOptions(),
      ]);
      failure = "";
    } catch (error) {
      failure = failureReason(error);
    }
  }

  function destination(channel: NotificationChannel): string {
    if (channel.format === null || channel.endpoint === null) {
      return options?.email_address
        ? t("Email to {address}", { address: options.email_address })
        : t("Email to your address");
    }
    const host = new URL(channel.endpoint).host;
    if (channel.format === "ntfy") return t("ntfy on {host}", { host });
    if (channel.format === "gotify") return t("Gotify on {host}", { host });
    return t("Another service on {host}", { host });
  }

  function moment(value: string): string {
    return new Date(value).toLocaleString(locale(), {
      dateStyle: "medium",
      timeStyle: "short",
    });
  }

  function saved(channel: NotificationChannel): void {
    const isNew = editing?.channel === null;
    editing = null;
    notify(
      isNew
        ? t("{name} added. Send a test to check it.", {
            name: channel.display_name,
          })
        : t("{name} saved.", { name: channel.display_name }),
      "positive",
    );
    void load();
  }

  async function test(channel: NotificationChannel): Promise<void> {
    busyId = channel.id;
    try {
      const result = await testChannel(channel.id);
      notify(
        result.success
          ? t("Test sent. It should arrive in a moment.")
          : t("The test was not delivered. {detail}", {
              detail: result.detail,
            }),
        result.success ? "positive" : "danger",
      );
    } catch (reason) {
      notify(
        reason instanceof Error ? reason.message : t("The test was not sent."),
        "danger",
      );
    } finally {
      busyId = "";
      void load();
    }
  }

  async function remove(channel: NotificationChannel): Promise<void> {
    const confirmed = await confirmAction({
      title: t("Delete {name}?", {
        name: channel.display_name,
      }),
      body:
        channel.kind === "email"
          ? t("Pandary sends you no more email about this workspace.")
          : t(
              "Pandary forgets its address and token, and sends nothing more there.",
            ),
      confirm: t("Delete"),
      tone: "danger",
    });
    if (!confirmed) return;
    busyId = channel.id;
    try {
      await deleteChannel(channel.id);
      notify(t("{name} deleted.", { name: channel.display_name }), "positive");
    } catch (reason) {
      notify(
        reason instanceof Error
          ? reason.message
          : t("It could not be deleted."),
        "danger",
      );
    } finally {
      busyId = "";
      await load();
    }
  }
</script>

<section class="card" aria-labelledby="notifications-title">
  <header>
    <div>
      <h2 id="notifications-title">{t("Notifications")}</h2>
      <p class="muted small-copy">
        {t(
          "A message when something is due, waits for review or went wrong. These are yours alone, for this workspace.",
        )}
      </p>
    </div>
    <button
      class="button"
      type="button"
      disabled={channels === null || channels.length >= MAX_CHANNELS}
      title={channels && channels.length >= MAX_CHANNELS
        ? t("{max, number} is the most you can have", { max: MAX_CHANNELS })
        : undefined}
      onclick={() => (editing = { channel: null })}
      ><Plus size={16} /> {t("Add")}</button
    >
  </header>

  {#if failure}
    <LoadError
      message={t("Could not load Notifications.")}
      reason={failure}
      onretry={load}
      stale={channels !== null}
    />
  {/if}
  {#if channels === null}
    {#if !failure}
      <p class="line muted" role="status">
        <LoaderCircle class="spin" size={16} />
        {t("Loading")}
      </p>
    {/if}
  {:else if channels.length === 0}
    <p class="line">
      {options?.email_available
        ? t(
            "Nothing is set up. Pandary can send messages by email, through ntfy or Gotify, which show them on your phone, or to another service.",
          )
        : t(
            "Nothing is set up. Pandary can send messages through ntfy or Gotify, which show them on your phone, or to another service.",
          )}
    </p>
  {:else}
    <ul>
      {#each channels as channel (channel.id)}
        <li class:off={!channel.enabled}>
          <div class="about">
            <strong>{channel.display_name}</strong>
            <span>
              {channel.enabled ? "" : `${t("Paused.")} `}{destination(channel)}
            </span>
            <span>{eventSummary(channel)}</span>
            {#if channel.last_error}
              <span class="problem"
                >{channel.last_error_at
                  ? t("Not delivered, {time}: {error}", {
                      time: moment(channel.last_error_at),
                      error: channel.last_error,
                    })
                  : t("Not delivered: {error}", {
                      error: channel.last_error,
                    })}</span
              >
            {:else if channel.last_success_at}
              <span
                >{t("Last sent {time}", {
                  time: moment(channel.last_success_at),
                })}</span
              >
            {/if}
          </div>
          <div class="actions">
            <button
              class="button small"
              type="button"
              disabled={Boolean(busyId)}
              onclick={() => void test(channel)}
            >
              {#if busyId === channel.id}<LoaderCircle
                  class="spin"
                  size={15}
                />{:else}<Send size={15} />{/if}
              {t("Send a test")}
            </button>
            <button
              class="icon-button"
              type="button"
              aria-label={t("Change {name}", {
                name: channel.display_name,
              })}
              title={t("Change")}
              disabled={Boolean(busyId)}
              onclick={() => (editing = { channel })}
              ><Pencil size={16} /></button
            >
            <button
              class="icon-button"
              type="button"
              aria-label={t("Delete {name}", {
                name: channel.display_name,
              })}
              title={t("Delete")}
              disabled={Boolean(busyId)}
              onclick={() => void remove(channel)}><Trash2 size={16} /></button
            >
          </div>
        </li>
      {/each}
    </ul>
  {/if}
  <p class="line small-copy muted phone">
    {t(
      "The Android app tells you by itself when a change you made on the phone needs your attention.",
    )}
  </p>
</section>

{#if editing}
  <NotificationChannelEditor
    channel={editing.channel}
    {emailAddress}
    onsaved={saved}
    onclose={() => (editing = null)}
  />
{/if}

<style>
  header,
  li {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
  }
  header {
    align-items: flex-start;
    padding: 1.15rem;
  }
  h2,
  p {
    margin: 0;
  }
  ul {
    margin: 0;
    padding: 0;
    list-style: none;
  }
  li {
    padding: 0.9rem 1.15rem;
    border-top: 1px solid var(--line);
  }
  .about {
    display: grid;
    min-width: 0;
    gap: 0.1rem;
  }
  .about span {
    color: var(--muted);
    font-size: 0.8rem;
    overflow-wrap: anywhere;
  }
  .about .problem {
    color: var(--danger);
  }
  .off strong {
    color: var(--muted);
  }
  .actions {
    display: flex;
    flex: none;
    align-items: center;
    gap: 0.4rem;
  }
  .line {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    padding: 0.9rem 1.15rem;
    border-top: 1px solid var(--line);
  }
  @media (max-width: 640px) {
    li {
      flex-direction: column;
      align-items: stretch;
    }
    .actions .button {
      flex: 1;
    }
  }
</style>
