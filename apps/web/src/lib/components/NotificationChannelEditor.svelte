<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import { untrack } from "svelte";
  import Dialog from "$lib/components/Dialog.svelte";
  import PasswordInput from "$lib/components/PasswordInput.svelte";
  import {
    destinationChanges,
    browserTimeZone,
    draftFrom,
    EMAIL_LABEL,
    events,
    formats,
    hourLabel,
    newDraft,
    saveChannel,
    type NotificationChannel,
    type NotificationEvent,
    type NotificationFormat,
  } from "$lib/notificationChannels";
  import { t } from "$lib/i18n";

  interface Props {
    channel: NotificationChannel | null;
    /** The account's address, while email can still be added. */
    emailAddress: string | null;
    onsaved: (channel: NotificationChannel) => void;
    onclose: () => void;
  }

  const { channel, emailAddress, onsaved, onclose }: Props = $props();

  const draft = $state(
    untrack(() =>
      channel ? draftFrom(channel) : newDraft(emailAddress ? "email" : "ntfy"),
    ),
  );
  let busy = $state(false);
  let error = $state("");

  /** Null for email, which needs no address or token. */
  const service = $derived(
    draft.service === "email" ? null : formats[draft.service],
  );
  const destinationChanged = $derived(destinationChanges(draft, channel));
  const tokenNeeded = $derived(
    Boolean(service?.tokenRequired) &&
      (!channel?.credential_present || destinationChanged),
  );
  const tokenHelp = $derived.by(() => {
    if (!channel?.credential_present) return undefined;
    if (!destinationChanged) return t("Saved. Leave this empty to keep it.");
    return service?.tokenRequired
      ? t("Enter it again, because the service or its address changed.")
      : t(
          "Enter it again if it is needed there. Otherwise the saved one is removed.",
        );
  });
  const localZone = browserTimeZone();

  function toggle(event: NotificationEvent): void {
    draft.events = draft.events.includes(event)
      ? draft.events.filter((item) => item !== event)
      : [...draft.events, event];
  }

  async function submit(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (busy) return;
    if (!draft.events.length) {
      error = t("Choose at least one thing to be told about.");
      return;
    }
    busy = true;
    error = "";
    const defaultName =
      draft.service === "email"
        ? "Email"
        : draft.service === "ntfy"
          ? "ntfy"
          : draft.service === "gotify"
            ? "Gotify"
            : "Another service";
    try {
      onsaved(
        await saveChannel(
          {
            ...draft,
            display_name: draft.display_name.trim() || defaultName,
          },
          channel,
        ),
      );
    } catch (reason) {
      error =
        reason instanceof Error
          ? reason.message
          : t("This could not be saved. Try again.");
    } finally {
      busy = false;
    }
  }
</script>

<Dialog
  labelledby="notification-editor-title"
  closeOnBackdrop={false}
  {busy}
  {onclose}
>
  <form class="card editor" onsubmit={submit}>
    <h2 id="notification-editor-title">
      {channel ? t("Change notifications") : t("Add notifications")}
    </h2>

    {#if channel?.kind !== "email"}
      <label class="field">
        <span>{t("Send with")}</span>
        <select class="input" bind:value={draft.service}>
          {#if emailAddress && !channel}
            <option value="email">{EMAIL_LABEL}</option>
          {/if}
          {#each Object.entries(formats) as [key, item] (key)}
            <option value={key as NotificationFormat}>{item.label}</option>
          {/each}
        </select>
        {#if !service}
          <small class="field-help"
            >{t("To {emailAddress}, the address you sign in with.", {
              emailAddress,
            })}</small
          >
        {/if}
      </label>
    {/if}
    {#if service}
      <label class="field">
        <span>{service.address}</span>
        <input
          class="input"
          bind:value={draft.endpoint}
          type="url"
          inputmode="url"
          autocapitalize="none"
          spellcheck="false"
          placeholder={service.placeholder}
          maxlength="2048"
          required
        />
        <small class="field-help">{service.help}</small>
      </label>
      <PasswordInput
        bind:value={draft.token}
        inputId="notification-token"
        label={service.token}
        autocomplete="off"
        maxlength={4096}
        required={tokenNeeded}
        help={tokenHelp}
      />
    {/if}
    <label class="field">
      <span>{t("Name")} <small>{t("optional")}</small></span>
      <input
        class="input"
        bind:value={draft.display_name}
        placeholder={service?.label ?? EMAIL_LABEL}
        maxlength="160"
      />
    </label>

    <fieldset>
      <legend>{t("Tell me when")}</legend>
      {#each Object.entries(events) as [key, item] (key)}
        <label class="choice">
          <input
            type="checkbox"
            checked={draft.events.includes(key as NotificationEvent)}
            onchange={() => toggle(key as NotificationEvent)}
          />
          <span
            >{item.label}{#if item.help}<small>{item.help}</small>{/if}</span
          >
        </label>
      {/each}
    </fieldset>

    {#if draft.events.includes("due")}
      <label class="field hour">
        <span>{t("Time for due dates")}</span>
        <select class="input" bind:value={draft.send_hour}>
          {#each Array.from({ length: 24 }, (_, hour) => hour) as hour (hour)}
            <option value={hour}>{hourLabel(hour)}</option>
          {/each}
        </select>
        <small class="field-help">
          {t("{timeZone} time.", {
            timeZone: draft.time_zone.replaceAll("_", " "),
          })}
          {#if draft.time_zone !== localZone}
            <button
              class="zone"
              type="button"
              onclick={() => (draft.time_zone = localZone)}
              >{t("Use {localZone}", {
                localZone: localZone.replaceAll("_", " "),
              })}</button
            >
          {/if}
        </small>
      </label>
    {/if}

    {#if channel}
      <label class="choice">
        <input type="checkbox" bind:checked={draft.enabled} />
        <span
          >{t("Send notifications")}<small
            >{t("Switch this off to pause them and keep the settings.")}</small
          ></span
        >
      </label>
    {/if}

    {#if error}<p class="form-error" role="alert">{error}</p>{/if}
    <footer>
      <button
        class="button ghost"
        type="button"
        disabled={busy}
        onclick={onclose}>{t("Cancel")}</button
      >
      <button class="button primary" type="submit" disabled={busy}>
        {#if busy}<LoaderCircle class="spin" size={16} />{/if}
        {t("Save")}
      </button>
    </footer>
  </form>
</Dialog>

<style>
  .editor {
    display: grid;
    width: min(100%, 31rem);
    max-height: calc(100dvh - 2.4rem);
    gap: 1rem;
    padding: 1.25rem;
    overflow: auto;
  }
  h2,
  p {
    margin: 0;
  }
  fieldset {
    display: grid;
    gap: 0.6rem;
    margin: 0;
    padding: 0;
    border: 0;
  }
  legend {
    padding: 0 0 0.45rem;
    font-size: 0.78rem;
    font-weight: 650;
  }
  .choice {
    display: flex;
    align-items: flex-start;
    gap: 0.6rem;
    font-size: 0.88rem;
  }
  .choice input {
    flex: none;
    width: 1.1rem;
    height: 1.1rem;
    margin-top: 0.1rem;
    accent-color: var(--accent);
  }
  .choice span {
    display: grid;
  }
  .choice small,
  .field-help {
    color: var(--muted);
    font-size: 0.75rem;
  }
  .field > span small {
    font-weight: 500;
  }
  .hour select {
    width: 8rem;
  }
  .zone {
    padding: 0;
    border: 0;
    background: none;
    color: var(--accent-ink);
    font: inherit;
    font-weight: 650;
    cursor: pointer;
  }
  .zone:hover {
    text-decoration: underline;
  }
  footer {
    display: flex;
    justify-content: flex-end;
    gap: 0.6rem;
  }
</style>
