<script lang="ts">
  import { page } from "$app/state";
  import type { Snippet } from "svelte";

  const { children }: { children: Snippet } = $props();
</script>

{#key page.params.id}
  {@render children()}
{/key}
