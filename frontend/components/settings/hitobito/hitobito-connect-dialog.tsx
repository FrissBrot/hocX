"use client";

import { FormEvent, ReactNode, useEffect, useId, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select } from "@/components/ui/select";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch } from "@/lib/api/client";
import { useHitobitoSourceName } from "@/lib/integrations/hitobito-source";

import { ChoiceCard } from "../external-sources-shared";
import {
  CATEGORY_ORDER, defaultDecision, errorCode, groupDepth, groupTree, HITOBITO_TIMEOUT_MS, hitobitoErrorKey, INTERVAL_HOURS, NEVER_CATEGORIES,
  type Decision, type HitobitoInstance, type HitobitoInstances, type HitobitoOptions, type HitobitoPreview, type HitobitoPreviewPerson,
  type HitobitoSyncResult,
} from "./hitobito-shared";

// «Mitglieder aus hitobito verbinden» (hocX 1.11, Plan 2026-11-29 Abschnitt 7/13.7 c). Eigenständiger
// Dialog mit stabiler Schnittstelle: Einstellungen › Externe Quellen und der Einrichtungs-Assistent
// (Schritt «Mitglieder») öffnen ihn gleich. Schritte:
//   Zugang (Instanz, Anleitung, Token, Zustimmung) › Gruppen & Rollen › Vorschau & Zuordnung ›
//   Abgleich (Intervall, Name) › Ergebnis.
// Der Token bleibt nur im Zustand dieses Dialogs (für die Abrufe der Vorschau) und wird nach dem
// Verbinden bzw. beim Schliessen verworfen. Nichts wird gespeichert, bevor «Verbinden» gedrückt ist.

type StepKey = "access" | "selection" | "preview" | "sync" | "result";
const STEPS: StepKey[] = ["access", "selection", "preview", "sync", "result"];
const OTHER = "__other__";

type HitobitoConnectDialogProps = {
  /** Schliessen ohne Ergebnis (Abbrechen, Escape) oder nach «Fertig» */
  onClose: () => void;
  /** Nach erfolgreichem Verbinden (Verbindung angelegt, erster Abgleich gelaufen) */
  onConnected?: (result: HitobitoSyncResult) => void;
  /** Vorgewählte Instanz (Host), z. B. «db.jubla.ch» */
  initialHost?: string;
  /** Einrichtungs-Assistent: AVV noch nicht angenommen (409 dpa_required) - statt der Fehlermeldung
   * zum Schritt «Vertrag & Datenschutz» führen */
  onDpaRequired?: () => void;
};

type PersonOption = { id: string; display_name: string };

/** Übersetzter Fehlertext zu einem Backend-Fehler. ``source``: Name der Datenbank (MiData, jubla.db,
 * cevi.db bzw. Verbindungsname) für {source} in den Texten, ohne ihn ein neutraler Begriff. */
export function useHitobitoErrorText(source?: string | null): (error: unknown, fallback: string) => string {
  const t = useTranslations("tenantSettings.externalSources.hitobito");
  const sourceName = useHitobitoSourceName();
  const name = source || sourceName(null, null);
  return (error, fallback) => {
    const key = hitobitoErrorKey(error);
    return key ? t(`errors.${key}`, { source: name }) : fallback;
  };
}

export function HitobitoConnectDialog({ onClose, onConnected, initialHost, onDpaRequired }: HitobitoConnectDialogProps) {
  const t = useTranslations("tenantSettings.externalSources.hitobito");
  const sourceNameOf = useHitobitoSourceName();
  const formId = useId();
  const instanceName = useId();
  const layerName = useId();
  const intervalLabel = useId();
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [meta, setMeta] = useState<HitobitoInstances | null>(null);
  const [host, setHost] = useState<string>(initialHost ?? "");
  const [token, setToken] = useState("");
  const [consent, setConsent] = useState(false);
  const [options, setOptions] = useState<HitobitoOptions | null>(null);
  const [groupIds, setGroupIds] = useState<string[]>([]);
  const [roleTypes, setRoleTypes] = useState<string[]>([]);
  const [preview, setPreview] = useState<HitobitoPreview | null>(null);
  const [decisions, setDecisions] = useState<Record<string, Decision>>({});
  const [others, setOthers] = useState<PersonOption[] | null>(null);
  const [intervalHours, setIntervalHours] = useState(24);
  const [name, setName] = useState("");
  const [result, setResult] = useState<HitobitoSyncResult | null>(null);
  const key = STEPS[step];
  const instance: HitobitoInstance | null = meta?.instances.find((entry) => entry.host === host) ?? null;
  const instanceKey = instance?.key ?? "other";
  // Name der gewählten Datenbank für die Texte (MiData, jubla.db, cevi.db; weitere Instanzen: Host)
  const source = sourceNameOf(instance ? instanceKey : null, instance ? host : null);
  const errorText = useHitobitoErrorText(source);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<HitobitoInstances>("/api/integrations/hitobito/instances")
      .then((data) => {
        if (cancelled || !data) return;
        setMeta(data);
        setHost((current) => current || data.instances.find((entry) => entry.key === "jubla")?.host || data.instances[0]?.host || "");
      })
      .catch((caught) => { if (!cancelled) setError(errorText(caught, t("loadError"))); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- einmal beim Öffnen
  }, []);

  useEffect(() => { setError(null); }, [step]);
  // Token nie länger halten als nötig: beim Schliessen des Dialogs verwerfen
  useEffect(() => () => { setToken(""); }, []);

  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (caught) {
      if (onDpaRequired && errorCode(caught) === "dpa_required") {
        onDpaRequired();
        return;
      }
      setError(errorText(caught, t("genericError")));
    } finally {
      setBusy(false);
    }
  }

  function applyOptions(data: HitobitoOptions) {
    setOptions(data);
    setGroupIds(data.groups.filter((group) => group.selectable && group.default_on).map((group) => group.id));
    setRoleTypes(data.role_types.filter((row) => row.selectable && row.default_on).map((row) => row.type));
    if (!name && data.layer_group_id) setName(data.layers.find((layer) => layer.id === data.layer_group_id)?.name ?? "");
  }

  async function loadOptions(layerId: string | null) {
    const data = await browserApiFetch<HitobitoOptions>("/api/integrations/hitobito/options", {
      method: "POST", timeoutMs: HITOBITO_TIMEOUT_MS, body: JSON.stringify({ host, token: token.trim(), layer_group_id: layerId }),
    });
    applyOptions(data);
  }

  async function loadPreview() {
    if (!options?.layer_group_id) return;
    const data = await browserApiFetch<HitobitoPreview>("/api/integrations/hitobito/preview", {
      method: "POST", timeoutMs: HITOBITO_TIMEOUT_MS,
      body: JSON.stringify({ host, token: token.trim(), selection: { layer_group_id: options.layer_group_id, group_ids: groupIds, role_types: roleTypes } }),
    });
    setPreview(data);
    setDecisions(Object.fromEntries(data.people.map((person) => [person.external_id, defaultDecision(person)])));
  }

  async function connect() {
    if (!options?.layer_group_id || !preview) return;
    const created = await browserApiFetch<HitobitoSyncResult>("/api/integrations/hitobito/connections", {
      method: "POST", timeoutMs: HITOBITO_TIMEOUT_MS,
      body: JSON.stringify({
        host, token: token.trim(), consent, display_name: name.trim() || null, sync_interval_minutes: intervalHours * 60,
        selection: { layer_group_id: options.layer_group_id, group_ids: groupIds, role_types: roleTypes },
        decisions: Object.entries(decisions).map(([externalId, decision]) => ({
          external_id: externalId, action: decision.action, participant_id: decision.action === "link" ? decision.participant_id : null,
        })),
      }),
    });
    setToken("");
    setResult(created);
    onConnected?.(created);
  }

  async function loadOthers() {
    if (others !== null) return;
    const list = await browserApiFetch<PersonOption[]>("/api/participants?include_former=true&limit=2000");
    setOthers((list ?? []).map((person) => ({ id: person.id, display_name: person.display_name })));
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !ready) return;
    if (key === "access") void run(async () => { await loadOptions(null); setStep(1); });
    else if (key === "selection") void run(async () => { await loadPreview(); setStep(2); });
    else if (key === "preview") setStep(3);
    else if (key === "sync") void run(async () => { await connect(); setStep(4); });
    else onClose();
  }

  const tokenValid = /^[A-Za-z0-9_-]{20,200}$/.test(token.trim());
  const ready = key === "access" ? Boolean(instance) && tokenValid && consent && Boolean(meta?.enabled) && Boolean(meta?.token_storage_available)
    : key === "selection" ? Boolean(options?.layer_group_id) && groupIds.length > 0 && roleTypes.length > 0
      : key === "preview" ? preview !== null && Object.values(decisions).every((decision) => decision.action !== "link" || decision.participant_id)
        : true;
  const submitLabel = key === "access" ? t("wizard.loadGroups") : key === "selection" ? t("wizard.toPreview")
    : key === "sync" ? t("wizard.connect") : key === "result" ? t("wizard.finish") : t("wizard.next");

  const levelCounts = useMemo(() => {
    const counts: Record<string, number> = { sure: 0, suggestion: 0, ambiguous: 0, new: 0 };
    for (const person of preview?.people ?? []) counts[person.level] += 1;
    return counts;
  }, [preview]);
  const actionCounts = useMemo(() => {
    const counts: Record<string, number> = { link: 0, create: 0, ignore: 0, later: 0 };
    for (const decision of Object.values(decisions)) counts[decision.action] += 1;
    return counts;
  }, [decisions]);

  const summary: { label: string; value: string | null }[] = [
    { label: t("summary.instance"), value: instance ? t(`instances.${instanceKey}.name`, { host }) : null },
    { label: t("summary.layer"), value: step > 0 && options?.layer_group_id ? options.layers.find((layer) => layer.id === options.layer_group_id)?.name ?? null : null },
    { label: t("summary.selection"), value: step > 1 ? t("summary.selectionValue", { groups: groupIds.length, roles: roleTypes.length }) : null },
    { label: t("summary.people", { source }), value: preview ? t("summary.peopleValue", { count: preview.people.length }) : null },
    { label: t("summary.decisions"), value: step > 2 ? t("summary.decisionsValue", actionCounts) : null },
  ];

  let body: ReactNode = null;
  if (key === "access") {
    body = (
      <>
        {meta && !meta.enabled ? <StatusBanner tone="neutral" message={t("disabled")} /> : null}
        {meta && meta.enabled && !meta.token_storage_available ? <StatusBanner tone="warning" message={t("errors.secret_storage_unavailable", { source })} /> : null}
        <fieldset className="external-sources-fieldset" disabled={busy}>
          <legend className="field-label">{t("form.instance")}</legend>
          <div className="external-sources-choices external-sources-choices-row">
            {(meta?.instances ?? []).map((entry) => (
              <ChoiceCard
                key={entry.host} name={instanceName} checked={host === entry.host} onSelect={() => setHost(entry.host)}
                title={t(`instances.${entry.key}.name`, { host: entry.host })} description={entry.host}
              />
            ))}
          </div>
        </fieldset>
        <section className="external-sources-callout hitobito-guide" aria-labelledby={`${formId}-guide`}>
          <strong id={`${formId}-guide`}>{t(`guide.${instanceKey === "jubla" ? "jubla" : "generic"}.title`)}</strong>
          <ol className="hitobito-guide-steps">
            {[1, 2, 3, 4, 5, 6].map((index) => <li key={index}>{t(`guide.${instanceKey === "jubla" ? "jubla" : "generic"}.step${index}`, { host, source })}</li>)}
          </ol>
          <span className="field-help">{t(`guide.${instanceKey === "jubla" ? "jubla" : "generic"}.who`)}</span>
          <span className="field-help">{t("guide.validity")}</span>
          <span className="field-help">{t("guide.events")}</span>
        </section>
        <label className="field-stack">
          <span className="field-label">{t("form.token")}</span>
          <input
            type="password" value={token} onChange={(event) => setToken(event.target.value)} autoComplete="off" spellCheck={false}
            maxLength={200} disabled={busy} aria-describedby={`${formId}-token-help`}
          />
          <span className="field-help" id={`${formId}-token-help`}>{t("form.tokenHelp")}</span>
        </label>
        <fieldset className="external-sources-fieldset" disabled={busy}>
          <legend className="field-label">{t("form.consentLegend")}</legend>
          <label className={`external-sources-choice${consent ? " is-checked" : ""}`}>
            <input type="checkbox" checked={consent} onChange={(event) => setConsent(event.target.checked)} />
            <span className="external-sources-choice-text">
              <span className="external-sources-choice-title">{t("form.consent")}</span>
              <span className="external-sources-choice-description">{t("form.consentHint", { source })}</span>
            </span>
          </label>
        </fieldset>
      </>
    );
  } else if (key === "selection" && options) {
    body = (
      <SelectionFields
        options={options} groupIds={groupIds} roleTypes={roleTypes} busy={busy} layerName={layerName}
        onGroups={setGroupIds} onRoleTypes={setRoleTypes}
        onLayer={(layerId) => void run(() => loadOptions(layerId))}
      />
    );
  } else if (key === "preview" && preview) {
    body = (
      <>
        {preview.warnings.map((warning) => <StatusBanner key={warning} tone="warning" message={t(`warnings.${warning}`)} />)}
        <section className="external-sources-kpis" aria-label={t("preview.countsLabel")}>
          <StatTile label={t("preview.level.sure")} value={levelCounts.sure} />
          <StatTile label={t("preview.level.suggestion")} value={levelCounts.suggestion + levelCounts.ambiguous} />
          <StatTile label={t("preview.level.new")} value={levelCounts.new} />
          <StatTile label={t("preview.onlyInHocx")} value={preview.only_in_hocx} hint={t("preview.onlyInHocxHint")} />
        </section>
        <div className="hitobito-preview-scroll">
          <DataTable
            className="hitobito-preview-table"
            columns={[t("preview.columns.person"), t("preview.columns.roles"), t("preview.columns.match"), t("preview.columns.decision")]}
            emptyMessage={t("preview.empty")}
          >
            {preview.people.map((person) => (
              <PreviewRow
                key={person.external_id} person={person} decision={decisions[person.external_id] ?? defaultDecision(person)} busy={busy}
                others={others} onLoadOthers={() => void run(loadOthers)}
                onChange={(decision) => setDecisions((current) => ({ ...current, [person.external_id]: decision }))}
              />
            ))}
          </DataTable>
        </div>
        <p className="field-help">{t("preview.note")}</p>
      </>
    );
  } else if (key === "sync") {
    body = (
      <>
        <div className="field-stack">
          <span className="field-label" id={intervalLabel}>{t("form.interval")}</span>
          <SegmentedControl
            aria-labelledby={intervalLabel}
            value={String(intervalHours)}
            onChange={(value) => setIntervalHours(Number(value))}
            options={INTERVAL_HOURS.map((hours) => ({ value: String(hours), label: t("form.intervalHours", { hours }), disabled: busy }))}
          />
          <span className="field-help">{t("form.intervalHelp")}</span>
        </div>
        <label className="field-stack">
          <span className="field-label">{t("form.name")}</span>
          <input type="text" value={name} onChange={(event) => setName(event.target.value)} maxLength={200} disabled={busy} />
        </label>
        <StatusBanner tone="neutral" message={t("form.exitRule")} />
        <div className="external-sources-callout">
          <strong>{t("neverImported.title")}</strong>
          <span>{t(`neverImported.${instanceKey === "jubla" ? "jubla" : "generic"}`)}</span>
        </div>
      </>
    );
  } else if (key === "result" && result) {
    body = (
      <>
        <StatusBanner tone="success" message={t("result.done")} />
        <section className="external-sources-kpis" aria-label={t("result.label")}>
          <StatTile label={t("result.created")} value={result.created} />
          <StatTile label={t("result.linked")} value={result.linked} />
          <StatTile label={t("result.pending")} value={result.pending + result.conflicts} hint={t("result.pendingHint")} />
        </section>
      </>
    );
  }

  return (
    <Modal
      open
      size="wide"
      className="external-sources-wizard hitobito-wizard"
      title={t("wizard.title")}
      description={t("wizard.description")}
      onClose={onClose}
      footer={
        <div className="modal-actions">
          {step === 0 || key === "result" ? (
            <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{key === "result" ? t("wizard.close") : t("wizard.cancel")}</button>
          ) : (
            <button type="button" className="button-ghost" onClick={() => setStep(step - 1)} disabled={busy}>{t("wizard.back")}</button>
          )}
          <span className="field-help external-sources-actions-note">{t("wizard.stepCounter", { step: step + 1, count: STEPS.length })}</span>
          <button type="submit" form={formId} className="button-primary" disabled={busy || !ready}>{busy ? t("wizard.working") : submitLabel}</button>
        </div>
      }
    >
      <form id={formId} className="section-stack" onSubmit={submit}>
        <ol className="wizard-steps external-sources-wizard-steps" aria-label={t("wizard.stepsLabel")}>
          {STEPS.map((entry, index) => (
            <li className="wizard-step" key={entry} aria-current={index === step ? "step" : undefined}>
              <span className={`wizard-step-dot${index === step ? " is-active" : ""}${index < step ? " is-done" : ""}`} aria-hidden="true">{index + 1}</span>
              <span className={`wizard-step-label${index === step ? " is-active" : ""}`}>
                <span className="visually-hidden">{t("wizard.stepOf", { step: index + 1, count: STEPS.length })} </span>
                {t(`wizard.steps.${entry}`)}
              </span>
              {index < STEPS.length - 1 ? <span className={`wizard-step-line${index < step ? " is-done" : ""}`} aria-hidden="true" /> : null}
            </li>
          ))}
        </ol>
        {/* Vorschau: Tabelle über die ganze Breite (Zusammenfassung nur in den übrigen Schritten) */}
        <div className={key === "preview" ? "hitobito-wide" : "external-sources-split"}>
          <div className="section-stack">
            <h3 className="external-sources-block-title external-sources-step-title">{t(`wizard.heading.${key}`)}</h3>
            {body}
            {error ? <StatusBanner tone="error" message={error} /> : null}
          </div>
          {key === "preview" ? null : <aside className="external-sources-summary" aria-labelledby={`${formId}-summary`}>
            <h3 className="external-sources-block-title" id={`${formId}-summary`}>{t("summary.title")}</h3>
            <dl className="external-sources-summary-list">
              {summary.map((row) => (
                <div key={row.label}>
                  <dt>{row.label}</dt>
                  <dd className={row.value ? undefined : "muted"}>{row.value ?? "–"}</dd>
                </div>
              ))}
            </dl>
          </aside>}
        </div>
      </form>
    </Modal>
  );
}

/** Gruppen- und Rollenauswahl (auch im Einstellungsdialog einer bestehenden Verbindung). */
export function SelectionFields({ options, groupIds, roleTypes, busy, layerName, onGroups, onRoleTypes, onLayer }: {
  options: HitobitoOptions; groupIds: string[]; roleTypes: string[]; busy: boolean; layerName: string;
  onGroups: (ids: string[]) => void; onRoleTypes: (types: string[]) => void; onLayer: (layerId: string) => void;
}) {
  const t = useTranslations("tenantSettings.externalSources.hitobito");
  const tree = groupTree(options.groups);
  const categories = CATEGORY_ORDER
    .map((category) => ({ category, rows: options.role_types.filter((row) => row.category === category) }))
    .filter((entry) => entry.rows.length > 0);
  const toggle = (list: string[], value: string, on: boolean) => (on ? [...new Set([...list, value])] : list.filter((item) => item !== value));

  return (
    <>
      {options.warnings.map((warning) => <StatusBanner key={warning} tone="warning" message={t(`warnings.${warning}`)} />)}
      {options.layers.length > 1 ? (
        <fieldset className="external-sources-fieldset" disabled={busy}>
          <legend className="field-label">{t("selection.layer")}</legend>
          <div className="external-sources-choices">
            {options.layers.map((layer) => (
              <ChoiceCard
                key={layer.id} name={layerName} checked={options.layer_group_id === layer.id} onSelect={() => onLayer(layer.id)}
                title={layer.name} description={t("selection.layerRoles", { count: layer.role_count })}
              />
            ))}
          </div>
        </fieldset>
      ) : null}
      {options.layer_group_id ? (
        <>
          <fieldset className="external-sources-fieldset" disabled={busy}>
            <legend className="field-label">{t("selection.groups")}</legend>
            <ul className="hitobito-check-list">
              {tree.map((group) => (
                <li key={group.id} className={`hitobito-check-item hitobito-depth-${Math.min(groupDepth(options.groups, group), 3)}`}>
                  <label className="checkbox-row">
                    <input
                      type="checkbox" checked={groupIds.includes(group.id)} disabled={!group.selectable}
                      onChange={(event) => onGroups(toggle(groupIds, group.id, event.target.checked))}
                    />
                    <span>{group.name}</span>
                    {group.kind === "alumni" ? <Badge variant="neutral">{t("selection.alumniGroup")}</Badge> : null}
                  </label>
                </li>
              ))}
            </ul>
          </fieldset>
          <fieldset className="external-sources-fieldset" disabled={busy}>
            <legend className="field-label">{t("selection.roles")}</legend>
            <p className="field-help">{t("selection.rolesHelp")}</p>
            {categories.filter((entry) => !NEVER_CATEGORIES.has(entry.category)).map(({ category, rows }) => {
              const selectable = rows.filter((row) => row.selectable).map((row) => row.type);
              const chosen = selectable.filter((type) => roleTypes.includes(type));
              return (
                <div key={category} className="hitobito-category">
                  <label className="checkbox-row hitobito-category-head">
                    <input
                      type="checkbox" checked={selectable.length > 0 && chosen.length === selectable.length} disabled={selectable.length === 0}
                      onChange={(event) => onRoleTypes(event.target.checked
                        ? [...new Set([...roleTypes, ...selectable])]
                        : roleTypes.filter((type) => !selectable.includes(type)))}
                    />
                    <strong>{t(`categories.${category}`)}</strong>
                    <span className="muted">{t("selection.chosenOf", { chosen: chosen.length, count: selectable.length })}</span>
                  </label>
                  <details className="hitobito-category-details">
                    <summary>{t("selection.adjustRoles")}</summary>
                    <ul className="hitobito-check-list">
                      {rows.map((row) => (
                        <li key={row.type} className="hitobito-check-item">
                          <label className="checkbox-row">
                            <input
                              type="checkbox" checked={roleTypes.includes(row.type)} disabled={!row.selectable}
                              onChange={(event) => onRoleTypes(toggle(roleTypes, row.type, event.target.checked))}
                            />
                            <span>{row.label}</span>
                          </label>
                        </li>
                      ))}
                    </ul>
                  </details>
                </div>
              );
            })}
          </fieldset>
          <div className="external-sources-callout">
            <strong>{t("selection.neverTitle")}</strong>
            <span>{t("selection.neverText")}</span>
          </div>
        </>
      ) : <StatusBanner tone="neutral" message={t("selection.chooseLayer")} />}
    </>
  );
}

function PreviewRow({ person, decision, busy, others, onLoadOthers, onChange }: {
  person: HitobitoPreviewPerson; decision: Decision; busy: boolean; others: PersonOption[] | null;
  onLoadOthers: () => void; onChange: (decision: Decision) => void;
}) {
  const t = useTranslations("tenantSettings.externalSources.hitobito");
  const name = [person.first_name, person.last_name].filter(Boolean).join(" ");
  const known = person.candidates.some((candidate) => candidate.id === decision.participant_id);
  const value = decision.action === "link" ? (known ? `link:${decision.participant_id}` : OTHER) : decision.action;
  const variant = person.level === "sure" ? "success" : person.level === "new" ? "info" : "warning";
  return (
    <tr>
      <td>
        <span className="external-sources-cell-text">
          <strong>{name}</strong>
          {person.email ? <span className="muted">{person.email}</span> : null}
          {person.shared_email ? <Badge variant="warning">{t("preview.sharedEmail")}</Badge> : null}
        </span>
      </td>
      <td className="muted">{person.roles.join(", ")}</td>
      <td><Badge variant={variant}>{t(`preview.level.${person.level}`)}</Badge></td>
      <td className="hitobito-decision-cell">
        <Select
          aria-label={t("preview.decisionFor", { name })}
          value={value}
          disabled={busy}
          onChange={(event) => {
            const next = event.target.value;
            if (next.startsWith("link:")) onChange({ action: "link", participant_id: next.slice(5) });
            else if (next === OTHER) { onLoadOthers(); onChange({ action: "link", participant_id: null }); }
            else onChange({ action: next as Decision["action"], participant_id: null });
          }}
        >
          {person.candidates.map((candidate) => (
            <option key={candidate.id} value={`link:${candidate.id}`}>{t("preview.linkWith", { name: candidate.display_name })}</option>
          ))}
          <option value={OTHER}>{t("preview.linkOther")}</option>
          <option value="create">{t("preview.create")}</option>
          <option value="later">{t("preview.later")}</option>
          <option value="ignore">{t("preview.ignore")}</option>
        </Select>
        {value === OTHER ? (
          <SearchableSelect<PersonOption, string>
            options={others ?? []}
            getId={(option) => option.id}
            getLabel={(option) => option.display_name}
            value={decision.participant_id}
            onChange={(option) => onChange({ action: "link", participant_id: option?.id ?? null })}
            placeholder={t("preview.choosePerson")}
            disabled={busy || others === null}
          />
        ) : null}
      </td>
    </tr>
  );
}
