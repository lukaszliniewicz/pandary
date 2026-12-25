<script lang="ts">
  import type { Snippet } from "svelte";
  import type { RichPart } from "$lib/i18n";

  const {
    parts,
    ...snippets
  }: { parts: RichPart[] } & Record<string, Snippet<[string]> | RichPart[]> =
    $props();

  const PLAIN_TAGS = ["b", "strong", "em", "i", "code", "kbd"];
  const snippetFor = (tag: string) =>
    snippets[tag] as Snippet<[string]> | undefined;
</script>

{#each parts as part, index (index)}{#if typeof part === "string"}{part}{:else if snippetFor(part.tag)}{@render snippetFor(
      part.tag,
    )?.(part.text)}{:else if PLAIN_TAGS.includes(part.tag)}<svelte:element
      this={part.tag}>{part.text}</svelte:element
    >{:else}{part.text}{/if}{/each}
