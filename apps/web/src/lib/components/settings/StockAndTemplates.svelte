<script lang="ts">
  import Archive from "@lucide/svelte/icons/archive";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Plus from "@lucide/svelte/icons/plus";
  import { api } from "$lib/api/client";
  import { confirmAction } from "$lib/confirm.svelte";
  import type {
    CustomPrinterMedia,
    LabelTemplateRevision,
    PrinterProfile,
    PrintingPolicy,
  } from "$lib/api/types";
  import { notify } from "$lib/stores/toasts";
  import RetiredList from "./RetiredList.svelte";
  import { locale, t, tc } from "$lib/i18n";

  interface Props {
    stock: CustomPrinterMedia[];
    templates: LabelTemplateRevision[];
    printers: PrinterProfile[];
    policy: PrintingPolicy | null;
    onaddstock: () => void;
    oneditstock: (stock: CustomPrinterMedia) => void;
    onedittemplate: (template: LabelTemplateRevision) => void;
    onchanged: () => Promise<void>;
  }

  const {
    stock,
    templates,
    printers,
    policy,
    onaddstock,
    oneditstock,
    onedittemplate,
    onchanged,
  }: Props = $props();

  let busyId = $state("");

  const usedStock = $derived(stock.filter((item) => !item.archived_at));
  const retiredStock = $derived(stock.filter((item) => item.archived_at));

  /** One row per template: its newest active revision, or else its newest one. */
  const newest = $derived.by(() => {
    const active = (item: LabelTemplateRevision) =>
      Number(item.lifecycle_state === "active");
    const ordered = [...templates].sort(
      (a, b) => active(b) - active(a) || b.revision - a.revision,
    );
    return ordered
      .filter(
        (item, index) =>
          ordered.findIndex((other) => other.stable_key === item.stable_key) ===
          index,
      )
      .sort((a, b) => a.display_name.localeCompare(b.display_name, locale()));
  });
  const usedTemplates = $derived(
    newest.filter((item) => item.lifecycle_state !== "retired"),
  );
  const retiredTemplates = $derived(
    newest.filter((item) => item.lifecycle_state === "retired"),
  );

  const size = (item: CustomPrinterMedia) =>
    item.height_mm === null
      ? t("{width} × continuous mm", { width: item.width_mm })
      : t("{width} × {height} mm", {
          width: item.width_mm,
          height: item.height_mm,
        });

  /** Who uses it, so that the answer to "can I retire this?" is already on screen. */
  const usedBy = (match: (printer: PrinterProfile) => boolean) =>
    printers
      .filter(
        (printer) => printer.lifecycle_state !== "retired" && match(printer),
      )
      .map((printer) => printer.display_name)
      .join(", ");
  const stockUse = (item: CustomPrinterMedia) => {
    const printers = usedBy((printer) => printer.media_profile_id === item.id);
    return printers ? t("Used by {printers}", { printers }) : "";
  };
  const templateUse = (item: LabelTemplateRevision) => {
    const printers = usedBy(
      (printer) => printer.default_template_key === item.stable_key,
    );
    const isDefault = policy?.default_template_key === item.stable_key;
    if (isDefault && printers)
      return t("Used by new labels, {printers}", { printers });
    if (isDefault) return t("Used by new labels");
    return printers ? t("Used by {printers}", { printers }) : "";
  };

  async function change(id: string, path: string, done: string): Promise<void> {
    if (busyId) return;
    busyId = id;
    try {
      await api(path, { method: "POST" });
      notify(done, "positive");
    } catch (error) {
      notify(
        error instanceof Error ? error.message : t("Could not save the change"),
        "danger",
      );
    }
    try {
      // After a refusal or a lost answer too, so that the list shows the truth.
      await onchanged();
    } finally {
      busyId = "";
    }
  }

  async function retireStock(item: CustomPrinterMedia): Promise<void> {
    if (
      await confirmAction({
        title: t("Retire {name}?", { name: item.display_name }),
        body: t(
          "It is no longer offered for printers. Earlier print jobs keep its size, and you can restore it later.",
        ),
        confirm: t("Retire stock"),
        tone: "danger",
      })
    )
      await change(
        item.id,
        `/printer-media/${item.id}/archive`,
        t("Label stock retired."),
      );
  }

  async function retireTemplate(item: LabelTemplateRevision): Promise<void> {
    if (
      await confirmAction({
        title: t("Retire {name}?", { name: item.display_name }),
        body: t(
          "It is no longer offered for labels. Queued labels keep their layout, and you can restore it later.",
        ),
        confirm: t("Retire template"),
        tone: "danger",
      })
    )
      await change(
        item.stable_key,
        `/label-templates/${encodeURIComponent(item.stable_key)}/retire`,
        t("Label template retired."),
      );
  }
</script>

{#snippet row(
  name: string,
  detail: string,
  use: string,
  edit: () => void,
  retire: () => void,
)}
  <li>
    <span
      ><strong>{name}</strong><small>{detail}</small>{#if use}<small
          >{use}</small
        >{/if}</span
    >
    <span class="actions"
      ><button
        class="icon-button"
        type="button"
        aria-label={t("Edit {name}", { name })}
        title={t("Edit")}
        disabled={Boolean(busyId)}
        onclick={edit}><Pencil size={15} /></button
      ><button
        class="icon-button"
        type="button"
        aria-label={t("Retire {name}", { name })}
        title={use || t("Retire")}
        disabled={Boolean(busyId) || Boolean(use)}
        onclick={retire}><Archive size={15} /></button
      ></span
    >
  </li>
{/snippet}

<div class="stock-and-templates">
  <section class="card" aria-labelledby="own-stock-title">
    <div class="card-header">
      <div>
        <h2 id="own-stock-title">{t("Your label stock")}</h2>
        <p class="muted small-copy">
          {t(
            "Sizes you added yourself. Built-in sizes are offered when you choose a printer.",
          )}
        </p>
      </div>
      <button class="button small" type="button" onclick={onaddstock}
        ><Plus size={15} /> {tc("labels", "Stock")}</button
      >
    </div>
    {#if usedStock.length}
      <ul>
        {#each usedStock as item (item.id)}
          {@render row(
            item.display_name,
            size(item),
            stockUse(item),
            () => oneditstock(item),
            () => void retireStock(item),
          )}
        {/each}
      </ul>
    {:else}<p class="none">{t("No sizes of your own.")}</p>{/if}
    <RetiredList
      title={t("Retired stock")}
      items={retiredStock.map((item) => ({
        id: item.id,
        name: item.display_name,
        detail: size(item),
      }))}
      {busyId}
      disabled={Boolean(busyId)}
      onrestore={(id) =>
        void change(
          id,
          `/printer-media/${id}/restore`,
          t("Label stock restored."),
        )}
    />
  </section>

  <section class="card" aria-labelledby="templates-title">
    <div class="card-header">
      <div>
        <h2 id="templates-title">{t("Label templates")}</h2>
        <p class="muted small-copy">
          {t(
            "Editing one saves a new revision. Queued labels keep the old one.",
          )}
        </p>
      </div>
    </div>
    <ul>
      {#each usedTemplates as item (item.stable_key)}
        {@render row(
          item.display_name,
          t("{key}, revision {revision}", {
            key: item.stable_key,
            revision: item.revision,
          }),
          templateUse(item),
          () => onedittemplate(item),
          () => void retireTemplate(item),
        )}
      {/each}
    </ul>
    <RetiredList
      title={t("Retired templates")}
      items={retiredTemplates.map((item) => ({
        id: item.stable_key,
        name: item.display_name,
        detail: t("{key}, revision {revision}", {
          key: item.stable_key,
          revision: item.revision,
        }),
      }))}
      {busyId}
      disabled={Boolean(busyId)}
      onrestore={(key) =>
        void change(
          key,
          `/label-templates/${encodeURIComponent(key)}/restore`,
          t("Label template restored."),
        )}
    />
  </section>
</div>

<style>
  .stock-and-templates {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 20rem), 1fr));
    align-items: start;
    gap: 1rem;
    margin-top: 1rem;
  }
  ul {
    margin: 0;
    padding: 0;
    list-style: none;
  }
  li {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
    padding: 0.7rem 1.2rem;
  }
  li + li {
    border-top: 1px solid var(--line);
  }
  li > span:first-child {
    display: grid;
    min-width: 0;
    gap: 0.1rem;
  }
  strong {
    overflow-wrap: anywhere;
    font-size: 0.84rem;
  }
  small,
  .none {
    color: var(--muted);
    font-size: 0.72rem;
  }
  .none {
    margin: 0;
    padding: 0.9rem 1.2rem;
  }
  .actions {
    display: flex;
    flex: 0 0 auto;
    gap: 0.3rem;
  }
</style>
