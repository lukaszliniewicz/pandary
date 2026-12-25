<script lang="ts">
  import Dialog from "$lib/components/Dialog.svelte";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Sparkles from "@lucide/svelte/icons/sparkles";
  import X from "@lucide/svelte/icons/x";
  import type { ProcessingProfile } from "$lib/api/types";
  import { t } from "$lib/i18n";
  const lifecycleLabels: Record<string, string> = {
    active: t("active"),
    draft: t("draft"),
    tested: t("tested"),
    retired: t("retired"),
  };
  const executionPolicyLabels: Record<string, string> = {
    unified: t("unified"),
    decomposed: t("decomposed"),
    adaptive: t("adaptive"),
  };
  interface Props {
    profileActivationPreview: {
      profile: ProcessingProfile;
      revision: ProcessingProfile["revisions"][number];
    } | null;
    busyId: string;
    profileStageAssignment: (
      stage: ProcessingProfile["revisions"][number]["stages"][number],
    ) => string;
    profilePricingImplications: (
      revision: ProcessingProfile["revisions"][number],
    ) => string[];
    confirmProfileActivation: () => Promise<void>;
  }
  // Svelte permits one $props declaration; native bindings require this destructuring to remain writable.
  let {
    profileActivationPreview = $bindable(),
    busyId,
    profileStageAssignment,
    profilePricingImplications,
    confirmProfileActivation,
  }: Props = $props();
</script>

{#if profileActivationPreview}
  {@const target = profileActivationPreview.revision}
  {@const profile = profileActivationPreview.profile}
  {@const current = profile.revisions.find(
    (revision) =>
      revision.id !== target.id && revision.lifecycle_state === "active",
  )}
  {@const pricingImplications = profilePricingImplications(target)}
  <Dialog
    labelledby="processing-activation-title"
    busy={busyId === target.id}
    onclose={() => (profileActivationPreview = null)}
  >
    <div class="modal card">
      <div class="card-header">
        <div>
          <p class="eyebrow">{t("Activation preview")}</p>
          <h2 id="processing-activation-title">
            {t("Activate processing revision")}
          </h2>
        </div>
        <button
          class="icon-button"
          type="button"
          aria-label={t("Close")}
          onclick={() => (profileActivationPreview = null)}
          ><X size={18} /></button
        >
      </div>
      <div class="activation-preview">
        <p>
          {t(
            "Review this immutable workflow cutover before changing which processing revision receives new runs.",
          )}
        </p>
        <dl class="preview-facts">
          <div>
            <dt>{t("Target revision")}</dt>
            <dd>
              {t("{name} v{revision} · {lifecycle}", {
                name: profile.display_name,
                revision: target.revision,
                lifecycle:
                  lifecycleLabels[target.lifecycle_state] ??
                  target.lifecycle_state,
              })}
            </dd>
          </div>
          <div>
            <dt>{t("Current active revision")}</dt>
            <dd>
              {current
                ? t("{name} v{revision}", {
                    name: profile.display_name,
                    revision: current.revision,
                  })
                : t("None recorded")}
            </dd>
          </div>
          <div>
            <dt>{t("Target execution policy")}</dt>
            <dd>
              {executionPolicyLabels[target.execution_policy] ??
                target.execution_policy}
            </dd>
          </div>
          <div>
            <dt>{t("Target stages")}</dt>
            <dd>
              {t("{count, plural, one {# stage} other {# stages}}", {
                count: target.stages.length,
              })}
            </dd>
          </div>
        </dl>
        <section class="preview-section">
          <strong>{t("Stages, tasks, and role/model assignments")}</strong>
          <ul>
            {#each target.stages as stage (stage.id)}<li>
                <b>{stage.key}</b> · {stage.task_contracts
                  .map((task) => task.display_name)
                  .join(" + ")} · {profileStageAssignment(stage)}
              </li>{/each}
          </ul>
        </section>
        <section class="preview-section">
          <strong>{t("Recorded model pricing implications")}</strong>
          {#if pricingImplications.length}<ul>
              {#each pricingImplications as implication, index (index)}<li>
                  {implication}
                </li>{/each}
            </ul>{:else}<p>
              {t(
                "No model pricing or cost fields are available for this revision's role assignments.",
              )}
            </p>{/if}
        </section>
        <div class="activation-warning">
          <Sparkles size={18} />
          <p>
            {t(
              "Confirming makes this revision the active profile for new runs. Existing runs remain pinned to their current revision.",
            )}
          </p>
        </div>
        <div class="modal-actions">
          <button
            class="button ghost"
            type="button"
            onclick={() => (profileActivationPreview = null)}
            >{t("Cancel")}</button
          ><button
            class="button primary"
            type="button"
            disabled={busyId === target.id}
            onclick={() => void confirmProfileActivation()}
            >{#if busyId === target.id}<LoaderCircle
                class="spin"
                size={16}
              />{/if}
            {t("Confirm activation")}</button
          >
        </div>
      </div>
    </div>
  </Dialog>
{/if}

<style>
  .card-header {
    gap: 1rem;
  }
  .modal {
    width: min(100%, 58rem);
    max-height: calc(100vh - 2rem);
    overflow: auto;
    box-shadow: var(--shadow-md);
  }
  .modal .eyebrow {
    margin-bottom: 0.2rem;
  }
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
    overflow-wrap: anywhere;
    font-size: 0.72rem;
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
  .preview-section b {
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
  @media (max-width: 700px) {
    .card-header {
      align-items: flex-start;
      flex-direction: column;
    }
    .preview-facts {
      grid-template-columns: 1fr;
    }
  }
</style>
