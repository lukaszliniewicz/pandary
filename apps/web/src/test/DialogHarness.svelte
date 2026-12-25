<script lang="ts">
  import Dialog from "$lib/components/Dialog.svelte";

  interface Props {
    busy?: boolean;
    withField?: boolean;
    nested?: boolean;
    onclosed?: (reason: string) => void;
    onshortcut?: (key: string) => void;
  }

  const {
    busy = false,
    withField = true,
    nested = false,
    onclosed = () => {},
    onshortcut = () => {},
  }: Props = $props();

  let open = $state(false);
  let innerOpen = $state(false);
</script>

<svelte:window onkeydown={(event) => onshortcut(event.key)} />

<button type="button" onclick={() => (open = true)}>Open editor</button>
<div
  data-testid="open-elsewhere"
  role="none"
  onclick={() => (open = true)}
></div>

{#if open}
  <Dialog
    labelledby="harness-title"
    {busy}
    onclose={(reason) => {
      onclosed(reason);
      open = false;
    }}
  >
    <div class="card" data-testid="card">
      <h2 id="harness-title">Edit place</h2>
      {#if withField}<input aria-label="Name" />{/if}
      <button type="button" onclick={() => (innerOpen = true)}>More</button>
      <button type="button" onclick={() => (open = false)}>Cancel</button>
      {#if nested && innerOpen}
        <Dialog
          labelledby="harness-inner"
          onclose={(reason) => {
            onclosed(`inner:${reason}`);
            innerOpen = false;
          }}
        >
          <div class="card">
            <h2 id="harness-inner">Discard changes?</h2>
            <button type="button">Keep editing</button>
          </div>
        </Dialog>
      {/if}
    </div>
  </Dialog>
{/if}
