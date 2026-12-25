<!-- The language this browser shows Pandary in. A change reloads the page. -->
<script lang="ts">
  import {
    chooseLanguage,
    chosenLanguage,
    LANGUAGES,
    t,
    type Language,
  } from "$lib/i18n";

  const { id }: { id?: string } = $props();

  const chosen = chosenLanguage() ?? "";
</script>

<select
  {id}
  class="select"
  aria-label={id ? undefined : t("Language")}
  value={chosen}
  onchange={(event) =>
    chooseLanguage((event.currentTarget.value || null) as Language | null)}
>
  <option value="">{t("The same as this browser")}</option>
  {#each Object.entries(LANGUAGES) as [language, name] (language)}
    <option lang={language} value={language}>{name}</option>
  {/each}
</select>
