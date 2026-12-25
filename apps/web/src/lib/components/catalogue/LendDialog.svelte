<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import { onMount } from "svelte";
  import { runCatalogueCommands } from "$lib/api/catalogueCommands";
  import { api, ApiError } from "$lib/api/client";
  import type { CatalogueCommand, LoanList } from "$lib/api/types";
  import { newUuid } from "$lib/browserCrypto";
  import Dialog from "$lib/components/Dialog.svelte";
  import { failureReason } from "$lib/components/LoadError.svelte";
  import { localToday } from "$lib/dueDates";
  import { changedMeanwhile, type Loan } from "$lib/loans";
  import { notify } from "$lib/stores/toasts";
  import { t } from "$lib/i18n";

  interface Props {
    records: readonly {
      id: string;
      title: string;
      lentTo?: string | null;
      /** The version on screen, so a loan made since is not replaced unseen. */
      version?: number;
    }[];
    /** The loan to correct, when there is one. */
    loan?: Loan | null;
    returnFocus?: HTMLElement | null;
    onclose: () => void;
    /** After saving, with the borrower's name as typed. */
    onlent: (lentTo: string) => void;
    /** Nothing was saved, because a record changed since it was read. */
    onstale: () => void;
  }

  const {
    records,
    loan = null,
    returnFocus = null,
    onclose,
    onlent,
    onstale,
  }: Props = $props();

  const uid = $props.id();
  // svelte-ignore state_referenced_locally
  let lentTo = $state(loan?.lentTo ?? "");
  // svelte-ignore state_referenced_locally
  let lentOn = $state(loan ? (loan.lentOn ?? "") : localToday());
  // svelte-ignore state_referenced_locally
  let dueBack = $state(loan?.dueBack ?? "");
  let borrowers = $state<string[]>([]);
  let saving = $state(false);
  let problem = $state("");
  // The same loan sent again after a lost answer is replayed, not repeated.
  let attempt = { content: "", operationId: "" };

  const single = $derived(records.length === 1 ? records[0]! : null);
  const heading = $derived(
    single
      ? loan
        ? t("Loan of “{title}”", { title: single.title })
        : t("Lend “{title}”", { title: single.title })
      : t("Lend {count, plural, one {# record} other {# records}}", {
          count: records.length,
        }),
  );
  const alreadyLent = $derived(
    loan ? [] : records.filter((record) => record.lentTo),
  );
  const backwards = $derived(
    Boolean(lentOn && dueBack) && dueBack < lentOn
      ? t("The return date is before the day it was lent.")
      : "",
  );

  onMount(async () => {
    try {
      ({ borrowers } = await api<LoanList>("/catalogue/loans?limit=1"));
    } catch {
      // Only suggestions; a name can always be typed.
    }
  });

  async function save(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    const name = lentTo.trim();
    if (!name || backwards || saving) return;
    const commands: CatalogueCommand[] = records.map((record) => ({
      op: "lend",
      node: record.id,
      ...(record.version ? { expected_version: record.version } : {}),
      lent_to: name,
      lent_on: lentOn || null,
      due_back: dueBack || null,
    }));
    const content = JSON.stringify(commands);
    if (attempt.content !== content)
      attempt = { content, operationId: newUuid() };
    saving = true;
    problem = "";
    try {
      await runCatalogueCommands(commands, {
        operationId: attempt.operationId,
      });
      onlent(name);
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        notify(changedMeanwhile(error), "danger");
        onstale();
      } else problem = failureReason(error);
    } finally {
      saving = false;
    }
  }
</script>

<Dialog
  labelledby={`${uid}-title`}
  align="top"
  busy={saving}
  {returnFocus}
  onclose={() => onclose()}
>
  <form class="lend-dialog card" onsubmit={save}>
    <header>
      <h2 id={`${uid}-title`}>{heading}</h2>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close")}
        disabled={saving}
        onclick={onclose}><X size={18} /></button
      >
    </header>
    {#if alreadyLent.length}
      <p class="already" role="note">
        {#if single}{t("{lentTo} has it now. This replaces that loan.", {
            lentTo: single.lentTo,
          })}
        {:else}{t(
            "{count, plural, one {# of them is lent out already. This replaces that loan.} other {# of them are lent out already. This replaces those loans.}}",
            { count: alreadyLent.length },
          )}{/if}
      </p>
    {/if}
    <label class="field">
      <span>{t("Lent to")}</span>
      <input
        class="input"
        data-autofocus
        bind:value={lentTo}
        list={`${uid}-borrowers`}
        maxlength="320"
        autocomplete="off"
        required
        disabled={saving}
      />
      <datalist id={`${uid}-borrowers`}>
        {#each borrowers as name (name)}<option value={name}></option>{/each}
      </datalist>
    </label>
    <div class="dates">
      <label class="field">
        <span>{t("Since")}</span>
        <input
          class="input"
          type="date"
          max="9999-12-31"
          bind:value={lentOn}
          disabled={saving}
        />
      </label>
      <label class="field">
        <span>{t("Due back, if agreed")}</span>
        <input
          class="input"
          type="date"
          min={lentOn || undefined}
          max="9999-12-31"
          bind:value={dueBack}
          disabled={saving}
        />
      </label>
    </div>
    {#if backwards || problem}
      <p class="problem" role="alert">{backwards || problem}</p>
    {/if}
    <footer>
      <button
        class="button ghost"
        type="button"
        disabled={saving}
        onclick={onclose}>{t("Cancel")}</button
      >
      <button
        class="button primary"
        type="submit"
        disabled={saving || !lentTo.trim() || Boolean(backwards)}
        >{#if saving}<LoaderCircle class="spin" size={16} />{/if}
        {loan ? t("Save") : t("Lend")}</button
      >
    </footer>
  </form>
</Dialog>

<style>
  .lend-dialog {
    display: grid;
    width: min(30rem, calc(100vw - 2rem));
    gap: 1rem;
    padding: 1.2rem;
  }
  header,
  footer {
    display: flex;
    align-items: center;
    gap: 0.6rem;
  }
  header {
    justify-content: space-between;
  }
  footer {
    justify-content: flex-end;
  }
  h2 {
    margin: 0;
    overflow-wrap: anywhere;
    font-size: 1.1rem;
  }
  p {
    margin: 0;
  }
  .already {
    color: var(--muted);
  }
  .problem {
    color: var(--danger);
  }
  .dates {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(11rem, 1fr));
    gap: 1rem;
  }
</style>
