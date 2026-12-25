<script lang="ts">
  import { onMount } from "svelte";
  import type { NodeCollection, NodeDetail } from "$lib/api/types";
  import CollectionMembershipEditor from "../CollectionMembershipEditor.svelte";

  const { initialCollections }: { initialCollections: NodeCollection[] } =
    $props();
  let record = $state<Pick<
    NodeDetail,
    "id" | "collections" | "collection_membership_version"
  > | null>(null);
  onMount(() => {
    record = {
      id: "node-1",
      collections: initialCollections,
      collection_membership_version: 3,
    };
  });
</script>

{#if record}
  <CollectionMembershipEditor
    nodeId={record.id}
    acceptedCollections={record.collections}
    membershipVersion={record.collection_membership_version}
    onserverrefresh={(detail) => {
      record = detail;
    }}
    onupdated={(view) => {
      record = {
        id: view.node_id,
        collections: view.collections,
        collection_membership_version: view.collection_membership_version,
      };
    }}
  />
{/if}
