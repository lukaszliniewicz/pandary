<script lang="ts">
  interface Props {
    title: string;
    description?: string;
    /** A small control shown right beside the title, such as an Add button. */
    titleAction?: import("svelte").Snippet;
    children?: import("svelte").Snippet;
  }

  const { title, description, titleAction, children }: Props = $props();
</script>

<header class="page-header">
  <div class="page-header-copy">
    {#if titleAction}
      <div class="page-title-row">
        <h1>{title}</h1>
        {@render titleAction()}
      </div>
    {:else}
      <h1>{title}</h1>
    {/if}
    {#if description}<p class="page-description">{description}</p>{/if}
  </div>
  {#if children}
    <div class="page-actions">{@render children()}</div>
  {/if}
</header>
