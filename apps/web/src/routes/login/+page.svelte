<script lang="ts">
  import AuthScreen from "$lib/components/AuthScreen.svelte";
  import { authState } from "$lib/stores/auth";
  import { t } from "$lib/i18n";
</script>

<svelte:head>
  <title>{t("Sign in — Pandary")}</title>
  <meta
    name="description"
    content={t("Sign in to your account on this Pandary server.")}
  />
</svelte:head>

{#if $authState.status === "anonymous"}
  <AuthScreen mode="login" />
{/if}
