<script lang="ts">
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import type { ModelEndpoint, Provider } from "$lib/api/types";
  import {
    modelCapabilityChanges,
    previewValue,
    recordedFields,
  } from "$lib/settings/providerPayloads";
  import Rich from "$lib/components/Rich.svelte";
  import { rich, t } from "$lib/i18n";
  interface Props {
    target: ModelEndpoint;
    current?: ModelEndpoint;
    provider?: Provider;
    busy: boolean;
    oncancel: () => void;
    onconfirm: () => void;
  }
  const { target, current, provider, busy, oncancel, onconfirm }: Props =
    $props();
  const capabilityChanges = $derived(modelCapabilityChanges(target, current));
  const lifecycleLabels: Record<string, string> = {
    active: t("active"),
    draft: t("draft"),
    tested: t("tested"),
    retired: t("retired"),
  };
  function limitSummary(
    contextLimit: number | null,
    outputLimit: number | null,
  ): string {
    if (contextLimit !== null && outputLimit !== null)
      return t("{contextLimit, number} / {outputLimit, number} tokens", {
        contextLimit,
        outputLimit,
      });
    if (contextLimit !== null)
      return t("{contextLimit, number} / not recorded tokens", {
        contextLimit,
      });
    if (outputLimit !== null)
      return t("not recorded / {outputLimit, number} tokens", {
        outputLimit,
      });
    return t("not recorded / not recorded tokens");
  }
</script>

<div class="activation-preview">
  <p>
    {t(
      "Review this immutable endpoint cutover before Pandary changes which revision is active.",
    )}
  </p>
  <dl class="preview-facts">
    <div>
      <dt>{t("Target revision")}</dt>
      <dd>
        {t("{alias} r{revision} · {lifecycle}", {
          alias: target.display_alias,
          revision: target.revision,
          lifecycle:
            lifecycleLabels[target.lifecycle_state] ?? target.lifecycle_state,
        })}
      </dd>
    </div>
    <div>
      <dt>{t("Current active same-alias revision")}</dt>
      <dd>
        {current
          ? t("{alias} r{revision}", {
              alias: current.display_alias,
              revision: current.revision,
            })
          : t("None recorded")}
      </dd>
    </div>
    <div>
      <dt>{t("Model and provider")}</dt>
      <dd>
        {target.provider_model_id} · {target.api_dialect.replaceAll("_", " ")} · {provider?.display_name ??
          target.connection_id} ({provider?.provider_type ??
          t("provider type not recorded")})
      </dd>
    </div>
    <div>
      <dt>{t("Context / output limits")}</dt>
      <dd>{limitSummary(target.context_limit, target.output_limit)}</dd>
    </div>
    <div>
      <dt>{t("Recorded pricing / cost fields")}</dt>
      <dd>{recordedFields(target.pricing)}</dd>
    </div>
  </dl>
  <section class="preview-section">
    <strong>{t("Declared and effective capability changes")}</strong>
    {#if capabilityChanges.length}
      <ul>
        {#each capabilityChanges as change (change.key)}<li>
            <Rich
              parts={rich(
                "<b>{key}</b> · declared {currentDeclared} → {targetDeclared} · effective {currentEffective} → {targetEffective}",
                {
                  key: change.key,
                  currentDeclared: previewValue(change.currentDeclared),
                  targetDeclared: previewValue(change.targetDeclared),
                  currentEffective: previewValue(change.currentEffective),
                  targetEffective: previewValue(change.targetEffective),
                },
              )}
            />
          </li>{/each}
      </ul>
    {:else}
      <p>
        {t(
          "No declared or effective capability values change from the current active same-alias revision.",
        )}
      </p>
    {/if}
  </section>
  <div class="activation-warning">
    <CircleAlert size={18} />
    <p>
      {t(
        "Confirming retires the current active endpoint for this alias, but does not retarget existing roles or workflows. Existing pinned runs remain pinned; adopt this revision through a workflow or role successor.",
      )}
    </p>
  </div>
  <div class="modal-actions">
    <button class="button ghost" type="button" onclick={oncancel}
      >{t("Cancel")}</button
    ><button
      class="button primary"
      type="button"
      disabled={busy}
      onclick={onconfirm}
      >{#if busy}<LoaderCircle class="spin" size={16} />{/if}
      {t("Confirm activation")}</button
    >
  </div>
</div>

<style>
  .activation-preview {
    display: grid;
    gap: 0.9rem;
    padding: 1.2rem;
  }
  .activation-preview > p {
    margin: 0;
    color: var(--muted);
    font-size: 0.78rem;
  }
  .preview-facts {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.55rem;
    margin: 0;
  }
  .preview-facts div {
    display: grid;
    gap: 0.15rem;
    padding: 0.65rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    background: var(--raised);
  }
  .preview-facts dt {
    color: var(--muted);
    font-size: 0.62rem;
    font-weight: 700;
    text-transform: uppercase;
  }
  .preview-facts dd {
    margin: 0;
    font-size: 0.72rem;
    overflow-wrap: anywhere;
  }
  .preview-section {
    display: grid;
    gap: 0.45rem;
    padding: 0.75rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    background: var(--raised);
  }
  .preview-section > strong {
    font-size: 0.75rem;
  }
  .preview-section p,
  .preview-section ul {
    margin: 0;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .preview-section ul {
    display: grid;
    gap: 0.25rem;
    padding-left: 1.15rem;
  }
  .preview-section :global(b) {
    color: var(--ink);
  }
  .activation-warning {
    display: flex;
    gap: 0.6rem;
    padding: 0.75rem;
    border: 1px solid color-mix(in srgb, var(--warning) 25%, var(--line));
    border-radius: 0.7rem;
    background: var(--warning-wash);
    color: var(--warning);
  }
  .activation-warning p {
    margin: 0;
    font-size: 0.72rem;
  }
  .modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.6rem;
  }
  @container (max-width: 52rem) {
    .preview-facts {
      grid-template-columns: 1fr 1fr;
    }
  }
  @container (max-width: 34rem) {
    .preview-facts {
      grid-template-columns: 1fr;
    }
  }
</style>
