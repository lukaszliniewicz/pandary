<script lang="ts">
  import Dialog from "$lib/components/Dialog.svelte";
  import { answerConfirmation, confirmation } from "$lib/confirm.svelte";
  import { t } from "$lib/i18n";
</script>

{#if confirmation.current}
  {@const request = confirmation.current}
  <!-- A question that replaces another opens afresh, with focus on it. -->
  {#key request}<Dialog
      role="alertdialog"
      labelledby="confirm-title"
      describedby={request.body ? "confirm-body" : undefined}
      align="top"
      onclose={() => answerConfirmation(false)}
    >
      <div class="confirm card">
        <h2 id="confirm-title">{request.title}</h2>
        {#if request.body}<p id="confirm-body">{request.body}</p>{/if}
        <footer>
          <button
            class="button ghost"
            type="button"
            data-autofocus
            onclick={() => answerConfirmation(false)}
            >{request.cancel ?? t("Cancel")}</button
          >
          <button
            class={request.tone === "danger"
              ? "button danger"
              : "button primary"}
            type="button"
            onclick={() => answerConfirmation(true)}>{request.confirm}</button
          >
        </footer>
      </div>
    </Dialog>{/key}
{/if}

<style>
  .confirm {
    display: grid;
    gap: 0.75rem;
    width: min(100%, 26rem);
    padding: 1.1rem 1.15rem 1rem;
    box-shadow: var(--shadow-md);
  }
  h2 {
    margin: 0;
    font-size: 1.02rem;
  }
  p {
    margin: 0;
    color: var(--muted);
    font-size: 0.86rem;
  }
  footer {
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 0.5rem;
    margin-top: 0.25rem;
  }
</style>
