<script lang="ts">
  import AuthScreen from "$lib/components/AuthScreen.svelte";
  import { authState } from "$lib/stores/auth";
  import { t } from "$lib/i18n";
</script>

<svelte:head>
  <title>{t("Set up this server — Pandary")}</title>
  <meta
    name="description"
    content={t("Create the first owner and workspace on this Pandary server.")}
  />
</svelte:head>

{#if $authState.status === "anonymous"}
  <AuthScreen
    mode="setup"
    bootstrapTokenRequired={$authState.bootstrapTokenRequired}
    bootstrapAvailable={$authState.bootstrapAvailable}
    bootstrapState={$authState.bootstrapState}
    bootstrapExpiresAt={$authState.bootstrapExpiresAt}
    canonicalOrigin={$authState.canonicalOrigin}
  />
{/if}
