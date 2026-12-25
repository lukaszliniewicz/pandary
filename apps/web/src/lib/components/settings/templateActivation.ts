import { api } from "$lib/api/client";
import type {
  LabelTemplateRevision,
  LabelTemplateSpecification,
  PrinterProfile,
  PrintingPolicy,
} from "$lib/api/types";
import { t } from "$lib/i18n";

type TemplateInput = Pick<
  LabelTemplateRevision,
  "id" | "stable_key" | "display_name" | "specification"
> & { activate: true };
type PolicyInput = Pick<
  PrintingPolicy,
  "default_profile_id" | "on_label_create" | "default_copies"
> & { expected_version: number };

export interface PendingTemplateActivation {
  template: TemplateInput;
  profiles: Array<{ id: string; version: number }>;
  policy: PolicyInput | null;
  created: LabelTemplateRevision | null;
}

type TemplateFieldsInput = Omit<
  LabelTemplateSpecification["fields"],
  "code"
> & { code?: boolean };

export function pendingTemplateActivation(draft: {
  id: string;
  key: string;
  name: string;
  layout: LabelTemplateSpecification["layout"];
  ecc: LabelTemplateSpecification["code"]["error_correction"];
  margin: number;
  fields: TemplateFieldsInput;
  profiles: PrinterProfile[];
  policy: PrintingPolicy | null;
  profileId: string;
  mode: PrintingPolicy["on_label_create"];
  copies: number;
}): PendingTemplateActivation {
  return {
    template: {
      id: draft.id,
      stable_key: draft.key.trim(),
      display_name: draft.name.trim(),
      activate: true,
      specification: {
        schema_version: 1,
        layout: draft.layout,
        code: {
          format: "qr",
          payload: "label_token",
          error_correction: draft.ecc,
          quiet_zone_modules: 4,
          minimum_module_dots: 2,
          preferred_module_dots: 3,
        },
        fields: { ...draft.fields, code: draft.fields.code ?? true },
        margins_mm: draft.margin,
        orientation: "auto",
      },
    },
    profiles: draft.profiles.map(({ id, version }) => ({ id, version })),
    policy: draft.policy
      ? {
          expected_version: draft.policy.version,
          default_profile_id: draft.profileId || null,
          on_label_create: draft.mode,
          default_copies: draft.copies,
        }
      : null,
    created: null,
  };
}

const fieldDefaults: LabelTemplateSpecification["fields"] = {
  human_code: true,
  code: true,
  name: true,
  kind: true,
  breadcrumb: false,
};

function sameSpecification(
  a: LabelTemplateSpecification,
  b: LabelTemplateSpecification,
): boolean {
  const bFields = { ...fieldDefaults, ...b.fields };
  return (
    a.schema_version === b.schema_version &&
    a.layout === b.layout &&
    a.margins_mm === b.margins_mm &&
    a.orientation === b.orientation &&
    (Object.keys(a.code) as Array<keyof typeof a.code>).every(
      (key) => a.code[key] === b.code[key],
    ) &&
    (Object.keys(a.fields) as Array<keyof typeof a.fields>).every(
      (key) => a.fields[key] === bFields[key],
    )
  );
}

/** Each endpoint commits independently. Reads reconcile lost acknowledgements;
 * original versions guard unfinished writes against competing edits. */
export async function resumeTemplateActivation(
  pending: PendingTemplateActivation,
): Promise<LabelTemplateRevision> {
  const templates = await api<LabelTemplateRevision[]>("/label-templates");
  let created = templates.find((value) => value.id === pending.template.id);
  if (created) {
    if (
      created.lifecycle_state !== "active" ||
      created.stable_key !== pending.template.stable_key ||
      created.display_name !== pending.template.display_name ||
      !sameSpecification(created.specification, pending.template.specification)
    ) {
      throw new Error(
        t(
          "The saved template changed or was retired. Stop recovery and review the current settings.",
        ),
      );
    }
  } else {
    if (pending.created)
      throw new Error(
        t(
          "The saved template is missing. Stop recovery and review the current settings.",
        ),
      );
    created = await api<LabelTemplateRevision>("/label-templates", {
      method: "POST",
      json: pending.template,
    });
  }
  pending.created = created;
  const pins = {
    default_template_key: created.stable_key,
    default_template_revision: created.revision,
  };
  const current = pending.profiles.length
    ? await api<PrinterProfile[]>("/printer-profiles")
    : [];
  for (const intended of pending.profiles) {
    const profile = current.find((value) => value.id === intended.id);
    if (!profile || profile.lifecycle_state !== "active")
      throw new Error(
        t(
          "The printer is missing or retired. Stop recovery and review the current settings.",
        ),
      );
    if (
      profile.default_template_key !== pins.default_template_key ||
      profile.default_template_revision !== pins.default_template_revision
    ) {
      if (profile.version !== intended.version)
        throw new Error(
          t(
            "The printer changed on another client. Stop recovery and review the current settings.",
          ),
        );
      await api(`/printer-profiles/${profile.id}`, {
        method: "PATCH",
        json: { expected_version: intended.version, ...pins },
      });
    }
  }
  if (pending.policy) {
    const policy = await api<PrintingPolicy>("/printing-policy");
    const desired = { ...pending.policy, ...pins };
    if (
      policy.default_template_key !== pins.default_template_key ||
      policy.default_template_revision !== pins.default_template_revision ||
      policy.default_profile_id !== desired.default_profile_id ||
      policy.on_label_create !== desired.on_label_create ||
      policy.default_copies !== desired.default_copies
    ) {
      if (policy.version !== desired.expected_version)
        throw new Error(
          t(
            "Printing defaults changed on another client. Stop recovery and review the current settings.",
          ),
        );
      await api("/printing-policy", { method: "PUT", json: desired });
    }
  }
  return created;
}
