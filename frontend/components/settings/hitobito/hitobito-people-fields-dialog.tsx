"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { browserApiFetch } from "@/lib/api/client";
import { useConnectionSourceName } from "@/lib/integrations/hitobito-source";

import type { ExternalConnection, HitobitoPersonFields } from "../external-sources-shared";
import { useHitobitoErrorText } from "./hitobito-connect-dialog";
import type { HitobitoOptions } from "./hitobito-shared";

// P6 (1.18): Verbindungs-Dialog «Übernahme» mit zwei Abschnitten - «Personenangaben übernehmen»
// (vier Schalter) und «Rollen als Funktion» (Rollentypen zählen/ausschliessen/zusammenlegen). Jeder
// Abschnitt speichert über einen eigenen Endpunkt (PUT …/person-fields bzw. …/roles-to-function).
// Backend: routes/hitobito_sources.py. Muster design-externe-quellen-2026-11-30.

const FIELD_KEYS = ["nickname", "address", "phone", "birthdate"] as const;
type FieldKey = (typeof FIELD_KEYS)[number];

function shortType(type: string): string {
  const parts = type.split("::");
  return parts[parts.length - 1] || type;
}

export function HitobitoPeopleFieldsDialog({ connection, onClose, onChanged }: {
  connection: ExternalConnection; onClose: () => void; onChanged: (connection: ExternalConnection) => void;
}) {
  const t = useTranslations("tenantSettings.externalSources.hitobito.fieldsDialog");
  const source = useConnectionSourceName()(connection);
  const errorText = useHitobitoErrorText(source);

  const current = connection.people?.person_fields;
  const [fields, setFields] = useState<HitobitoPersonFields>({
    nickname: current?.nickname ?? false, address: current?.address ?? false,
    phone: current?.phone ?? false, birthdate: current?.birthdate ?? false,
  });
  const rtf = connection.people?.roles_to_function;
  const circleBound = Boolean(connection.people?.function_circle_bound);
  const roleTypes = useMemo(() => connection.people?.role_types ?? [], [connection.people?.role_types]);
  const [rolesEnabled, setRolesEnabled] = useState<boolean>(rtf?.enabled ?? false);
  const [include, setInclude] = useState<Set<string>>(
    () => new Set(rtf?.include?.length ? rtf.include : roleTypes),
  );
  const [merge, setMerge] = useState<Record<string, string>>(() => ({ ...(rtf?.merge ?? {}) }));
  const [confirmCircle, setConfirmCircle] = useState(false);

  const [labels, setLabels] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<"fields" | "roles" | null>(null);
  const [message, setMessage] = useState<{ tone: "error" | "success"; text: string } | null>(null);

  // Rollentyp-Bezeichnungen (öffentlich, zwischengespeichert) im Hintergrund laden; bis dahin der
  // Kurzname. Ein Fehler lässt die Tabelle mit Kurznamen bestehen (kein harter Ladefehler).
  useEffect(() => {
    let active = true;
    browserApiFetch<HitobitoOptions>(`/api/integrations/hitobito/connections/${connection.id}/options`, { timeoutMs: 90_000 })
      .then((data) => {
        if (!active) return;
        setLabels(Object.fromEntries(data.role_types.map((row) => [row.type, row.label])));
      })
      .catch(() => undefined);
    return () => { active = false; };
  }, [connection.id]);

  const labelOf = useCallback((type: string) => labels[type] ?? shortType(type), [labels]);

  async function saveFields() {
    if (busy) return;
    setBusy("fields");
    setMessage(null);
    try {
      const updated = await browserApiFetch<ExternalConnection>(
        `/api/integrations/hitobito/connections/${connection.id}/person-fields`,
        { method: "PUT", body: JSON.stringify(fields) },
      );
      onChanged(updated);
      setMessage({ tone: "success", text: t("fields.saved") });
    } catch (caught) {
      setMessage({ tone: "error", text: errorText(caught, t("saveError")) });
    } finally {
      setBusy(null);
    }
  }

  async function saveRoles() {
    if (busy) return;
    setBusy("roles");
    setMessage(null);
    try {
      const updated = await browserApiFetch<ExternalConnection>(
        `/api/integrations/hitobito/connections/${connection.id}/roles-to-function`,
        {
          method: "PUT",
          body: JSON.stringify({
            enabled: rolesEnabled,
            include: rolesEnabled ? roleTypes.filter((type) => include.has(type)) : [],
            merge: rolesEnabled ? merge : {},
            confirm_circle: confirmCircle,
          }),
        },
      );
      onChanged(updated);
      setMessage({ tone: "success", text: t("roles.saved") });
    } catch (caught) {
      setMessage({ tone: "error", text: errorText(caught, t("saveError")) });
    } finally {
      setBusy(null);
    }
  }

  function toggleInclude(type: string, on: boolean) {
    setInclude((old) => {
      const next = new Set(old);
      if (on) next.add(type); else { next.delete(type); }
      return next;
    });
    if (!on) setMerge((old) => { const next = { ...old }; delete next[type]; return next; });
  }

  // Zusammenlegen: Ziel ist ein anderer gezählter Rollentyp
  const mergeTargets = roleTypes.filter((type) => include.has(type));
  const mustConfirm = rolesEnabled && circleBound;

  return (
    <Modal
      open size="wide" title={t("title", { name: connection.display_name })} description={t("description", { source })} onClose={onClose}
      footer={<div className="modal-actions"><button type="button" className="button-ghost" onClick={onClose} disabled={busy !== null}>{t("close")}</button></div>}
    >
      <div className="section-stack" data-help-id="hitobito_people_fields">
        {message ? <StatusBanner tone={message.tone} message={message.text} /> : null}

        <section className="external-sources-block" aria-labelledby={`hito-fields-${connection.id}`}>
          <h3 className="external-sources-block-title" id={`hito-fields-${connection.id}`}>{t("fields.title")}</h3>
          <p className="field-help">{t("fields.help", { source })}</p>
          <div className="section-stack hitobito-fields-switches">
            {FIELD_KEYS.map((key: FieldKey) => (
              <Switch
                key={key}
                checked={fields[key]}
                onChange={(value) => setFields((old) => ({ ...old, [key]: value }))}
                disabled={busy !== null}
                label={t(`fields.labels.${key}`)}
                help={t(`fields.hints.${key}`)}
              />
            ))}
          </div>
          <p className="field-help">{t("fields.never", { source })}</p>
          <div className="modal-actions">
            <button type="button" className="button-secondary" onClick={() => void saveFields()} disabled={busy !== null}>
              {busy === "fields" ? t("working") : t("fields.save")}
            </button>
          </div>
        </section>

        <section className="external-sources-block" aria-labelledby={`hito-roles-${connection.id}`} data-help-id="hitobito_roles_to_function">
          <h3 className="external-sources-block-title" id={`hito-roles-${connection.id}`}>{t("roles.title")}</h3>
          <Switch
            checked={rolesEnabled}
            onChange={setRolesEnabled}
            disabled={busy !== null}
            label={t("roles.toggle")}
            help={t("roles.toggleHelp", { source })}
          />
          {rolesEnabled && circleBound ? (
            <StatusBanner tone="info" message={t("roles.circleInfo")} />
          ) : null}
          {mustConfirm ? (
            <Switch
              checked={confirmCircle}
              onChange={setConfirmCircle}
              disabled={busy !== null}
              label={t("roles.circleConfirm", { source })}
            />
          ) : null}
          {rolesEnabled ? (
            roleTypes.length === 0 ? (
              <p className="field-help">{t("roles.noTypes")}</p>
            ) : (
              <DataTable
                columns={[
                  { key: "type", label: t("roles.columns.type") },
                  { key: "count", label: t("roles.columns.count") },
                  { key: "merge", label: t("roles.columns.merge") },
                ]}
                className="external-sources-mini-table"
              >
                {roleTypes.map((type) => (
                  <tr key={type}>
                    <td>{labelOf(type)}</td>
                    <td>
                      <Switch
                        checked={include.has(type)}
                        onChange={(value) => toggleInclude(type, value)}
                        disabled={busy !== null}
                        ariaLabel={t("roles.countFor", { role: labelOf(type) })}
                        label={<span className="visually-hidden">{t("roles.countFor", { role: labelOf(type) })}</span>}
                      />
                    </td>
                    <td>
                      <SearchableSelect<string, string>
                        options={mergeTargets.filter((target) => target !== type)}
                        getId={(target) => target}
                        getLabel={(target) => labelOf(target)}
                        value={merge[type] ?? null}
                        onChange={(target) => setMerge((old) => {
                          const next = { ...old };
                          if (target) next[type] = target; else delete next[type];
                          return next;
                        })}
                        placeholder={t("roles.mergeNone")}
                        disabled={busy !== null || !include.has(type)}
                        triggerProps={{ "aria-label": t("roles.mergeFor", { role: labelOf(type) }) }}
                      />
                    </td>
                  </tr>
                ))}
              </DataTable>
            )
          ) : null}
          <p className="field-help">{t("roles.help")}</p>
          <div className="modal-actions">
            <button type="button" className="button-secondary" onClick={() => void saveRoles()}
              disabled={busy !== null || (mustConfirm && !confirmCircle)}>
              {busy === "roles" ? t("working") : t("roles.save")}
            </button>
          </div>
        </section>
      </div>
    </Modal>
  );
}
