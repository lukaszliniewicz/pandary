<script lang="ts">
  import PasswordReset from "$lib/components/PasswordReset.svelte";
  import { t } from "$lib/i18n";
</script>

<svelte:head>
  <title>{t("Reset your password — Pandary")}</title>
  <meta name="referrer" content="no-referrer" />
</svelte:head>

<PasswordReset />
