<script lang="ts">
  import Eye from "@lucide/svelte/icons/eye";
  import EyeOff from "@lucide/svelte/icons/eye-off";
  import type { HTMLInputAttributes } from "svelte/elements";
  import { t } from "$lib/i18n";

  let {
    value = $bindable(),
    inputId,
    label,
    name,
    autocomplete,
    minlength,
    maxlength,
    required = false,
    disabled = false,
    help,
    autocapitalize = "none",
    spellcheck = false,
  }: {
    value: string;
    inputId: string;
    label: string;
    name?: string;
    autocomplete?: HTMLInputAttributes["autocomplete"];
    minlength?: number;
    maxlength?: number;
    required?: boolean;
    disabled?: boolean;
    help?: string;
    autocapitalize?: HTMLInputAttributes["autocapitalize"];
    spellcheck?: HTMLInputAttributes["spellcheck"];
  } = $props();

  let visible = $state(false);
</script>

<div class="field">
  <label class="field-label" for={inputId}>{label}</label>
  <div class="password-control">
    <input
      class="input"
      id={inputId}
      {name}
      bind:value
      type={visible ? "text" : "password"}
      {autocomplete}
      {minlength}
      {maxlength}
      {required}
      {disabled}
      {autocapitalize}
      {spellcheck}
    />
    <button
      class="password-toggle"
      type="button"
      {disabled}
      aria-label={visible
        ? t("Hide {label}", { label })
        : t("Show {label}", { label })}
      aria-pressed={visible}
      onclick={() => (visible = !visible)}
    >
      {#if visible}<EyeOff size={18} />{:else}<Eye size={18} />{/if}
    </button>
  </div>
  {#if help}<small class="field-help">{help}</small>{/if}
</div>

<style>
  .password-control {
    position: relative;
  }

  .password-control .input {
    padding-right: 3rem;
  }

  .field-help {
    color: var(--muted);
    font-size: 0.72rem;
  }

  .password-toggle {
    position: absolute;
    top: 50%;
    right: 0.35rem;
    display: inline-grid;
    width: 2rem;
    height: 2rem;
    padding: 0;
    place-items: center;
    transform: translateY(-50%);
    border: 0;
    border-radius: 0.55rem;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
  }

  .password-toggle:hover,
  .password-toggle:focus-visible {
    background: var(--paper);
    color: var(--ink);
  }
  .password-toggle:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }

  .password-toggle:focus-visible {
    box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent) 34%, transparent);
  }
</style>
