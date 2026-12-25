<script lang="ts">
  import Plus from "@lucide/svelte/icons/plus";
  import Trash2 from "@lucide/svelte/icons/trash-2";
  import type { TaskContract, ToolPolicy } from "$lib/api/types";
  import type {
    StageDraft,
    ExecutionPolicy,
    RoleAssignment,
  } from "$lib/settings/processingProfiles";
  import { t } from "$lib/i18n";
  interface Props {
    stages: StageDraft[];
    executionMode: "provider" | "passive";
    executionPolicy: ExecutionPolicy;
    tasks: TaskContract[];
    roleAssignmentsFor: (stage: StageDraft) => RoleAssignment[];
    toolPoliciesFor: (stage: StageDraft) => ToolPolicy[];
    endpointName: (id: string) => string;
    newStage: (position: number) => StageDraft;
    toggleTask: (stage: StageDraft, key: string) => void;
  }
  // Svelte permits one $props declaration; native bindings require this destructuring to remain writable.
  let {
    stages = $bindable(),
    executionMode,
    executionPolicy,
    tasks,
    roleAssignmentsFor,
    toolPoliciesFor,
    endpointName,
    newStage,
    toggleTask,
  }: Props = $props();
</script>

<div class="stage-editor-heading">
  <div>
    <strong>{t("Stages")}</strong><small
      >{executionPolicy === "unified"
        ? t("Unified always uses exactly one stage.")
        : t(
            "Tasks selected in one stage are sent to one role/model call.",
          )}</small
    >
  </div>
  {#if executionPolicy !== "unified"}<button
      class="button small"
      type="button"
      onclick={() => (stages = [...stages, newStage(stages.length)])}
      ><Plus size={15} /> {t("Add stage")}</button
    >{/if}
</div>
<div class="stage-editor">
  {#each stages as stage, index (stage.id)}<article class="stage-edit">
      <div class="stage-edit-heading">
        <span>{index + 1}</span><input
          class="input"
          bind:value={stage.stableKey}
          aria-label={t("Stage {index} key", { index: index + 1 })}
          required
        /><button
          type="button"
          aria-label={t("Remove stage")}
          disabled={executionPolicy === "unified" || stages.length === 1}
          onclick={() =>
            (stages = stages.filter((item) => item.id !== stage.id))}
          ><Trash2 size={16} /></button
        >
      </div>
      <div class="two-column">
        <label class="field"
          ><span>{t("Active role assignment")}</span><select
            class="select"
            bind:value={stage.roleRevisionId}
            disabled={executionMode === "passive"}
            required={executionMode === "provider"}
            ><option value="">{t("Choose a role")}</option
            >{#if stage.roleRevisionId && !roleAssignmentsFor(stage).some((assignment) => assignment.id === stage.roleRevisionId)}<option
                value={stage.roleRevisionId}
                >{t("Current role revision")}</option
              >{/if}
            >{#each roleAssignmentsFor(stage) as assignment (assignment.id)}<option
                value={assignment.id}
                >{assignment.lifecycle_state === "active"
                  ? t("{role} → {endpoint}", {
                      role: assignment.role.display_name,
                      endpoint: endpointName(assignment.primary_endpoint_id),
                    })
                  : t("{role} → {endpoint} (current revision)", {
                      role: assignment.role.display_name,
                      endpoint: endpointName(assignment.primary_endpoint_id),
                    })}</option
              >{/each}</select
          ></label
        ><label class="field"
          ><span>{t("Reasoning preset")}</span><select
            class="select"
            bind:value={stage.reasoningPreset}
            ><option value="minimal">{t("Minimal")}</option><option value="fast"
              >{t("Fast")}</option
            ><option value="balanced">{t("Balanced")}</option><option
              value="careful">{t("Careful")}</option
            ><option value="deep">{t("Deep")}</option></select
          ></label
        >
      </div>
      <fieldset class="task-picker">
        <legend>{t("Tasks combined in this call")}</legend
        >{#each tasks as task (task.key)}<label
            ><input
              type="checkbox"
              checked={stage.taskKeys.includes(task.key)}
              onchange={() => toggleTask(stage, task.key)}
            /><span
              >{task.display_name}<small
                >{Object.keys(
                  (task.capability_requirements.all_of as object | undefined) ??
                    {},
                ).join(", ")}</small
              ></span
            ></label
          >{/each}
      </fieldset>
      <div class="three-column">
        <label class="field"
          ><span>{t("Tool policy")}</span><select
            class="select"
            bind:value={stage.toolPolicyRevisionId}
            ><option value="">{t("No model tools")}</option
            >{#if stage.toolPolicyRevisionId && !toolPoliciesFor(stage).some((policy) => policy.id === stage.toolPolicyRevisionId)}<option
                value={stage.toolPolicyRevisionId}
                >{t("Current tool policy revision")}</option
              >{/if}
            >{#each toolPoliciesFor(stage) as policy (policy.id)}<option
                value={policy.id}
                >{policy.lifecycle_state === "active"
                  ? t("{name} v{revision}", {
                      name: policy.display_name,
                      revision: policy.revision,
                    })
                  : t("{name} v{revision} (current revision)", {
                      name: policy.display_name,
                      revision: policy.revision,
                    })}</option
              >{/each}</select
          ></label
        ><label class="field"
          ><span>{t("Timeout (seconds)")}</span><input
            class="input"
            bind:value={stage.timeoutSeconds}
            type="number"
            min="1"
            max="900"
          /></label
        ><label class="field"
          ><span>{t("Attempts")}</span><input
            class="input"
            bind:value={stage.maximumAttempts}
            type="number"
            min="1"
            max="10"
          /></label
        >
      </div>
    </article>{/each}
</div>

<style>
  .stage-editor-heading {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
  }
  .stage-editor-heading > div {
    display: grid;
  }
  .stage-editor-heading small {
    color: var(--muted);
    font-size: 0.68rem;
  }
  .stage-editor {
    display: grid;
    gap: 0.7rem;
  }
  .stage-edit {
    display: grid;
    gap: 0.7rem;
    padding: 0.8rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
    background: var(--raised);
  }
  .stage-edit-heading {
    display: grid;
    grid-template-columns: auto 1fr auto;
    align-items: center;
    gap: 0.55rem;
  }
  .stage-edit-heading > span {
    display: grid;
    width: 1.8rem;
    height: 1.8rem;
    place-items: center;
    border-radius: 50%;
    background: var(--accent);
    color: white;
    font-size: 0.7rem;
    font-weight: 700;
  }
  .stage-edit-heading > button {
    display: grid;
    padding: 0.35rem;
    border: 0;
    background: transparent;
    color: var(--danger);
    cursor: pointer;
  }
  .task-picker {
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 0.35rem;
    padding: 0.6rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
  }
  .task-picker legend {
    padding: 0 0.35rem;
    color: var(--muted);
    font-size: 0.67rem;
  }
  .task-picker label {
    display: flex;
    gap: 0.45rem;
    padding: 0.45rem;
    border-radius: 0.45rem;
    background: var(--paper);
    font-size: 0.7rem;
  }
  .task-picker input {
    accent-color: var(--accent);
  }
  .task-picker span {
    display: grid;
  }
  .task-picker small {
    color: var(--muted);
    font-size: 0.58rem;
  }
  @media (max-width: 700px) {
    .stage-editor-heading {
      align-items: flex-start;
      flex-direction: column;
    }
    .task-picker {
      grid-template-columns: 1fr;
    }
  }
</style>
