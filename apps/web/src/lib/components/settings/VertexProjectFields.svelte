<script lang="ts">
  import Rich from "$lib/components/Rich.svelte";
  import { rich, t } from "$lib/i18n";
  let {
    authStrategy,
    project = $bindable(),
    location = $bindable(),
  }: {
    authStrategy: "api_key" | "bearer_token" | "service_account" | "none";
    project: string;
    location: string;
  } = $props();
</script>

<div class="two-column">
  <label class="field">
    <span>{t("Google Cloud project")}</span>
    <input
      class="input"
      bind:value={project}
      aria-label={t("Google Cloud project")}
      required
      disabled={authStrategy === "service_account"}
      placeholder={authStrategy === "service_account"
        ? t("Derived from service account JSON")
        : "my-google-cloud-project"}
    />
    <small>
      {authStrategy === "service_account"
        ? t("Read from project_id in the credential.")
        : t("Required for token-based Vertex authentication.")}
    </small>
  </label>
  <label class="field">
    <span>{t("Default Vertex location")}</span>
    <input
      class="input"
      bind:value={location}
      aria-label={t("Default Vertex location")}
      required
      placeholder="global"
    />
    <small>
      <Rich
        parts={rich(
          "Generation normally uses global. Gemini Embedding 2 overrides this endpoint-by-endpoint with <code>us</code>.",
        )}
      />
    </small>
  </label>
</div>
