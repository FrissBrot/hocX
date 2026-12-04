"use client";

import { useCallback, useEffect, useId, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { Modal } from "@/components/ui/modal";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
import { LoadState } from "@/components/ui/load-state";
import { Switch } from "@/components/ui/switch";
import { browserApiFetch } from "@/lib/api/client";
import { useConnectionSourceName } from "@/lib/integrations/hitobito-source";
import { formatDate } from "@/lib/utils/format";

import type { ExternalConnection } from "../external-sources-shared";
import { SelectionFields, useHitobitoErrorText } from "./hitobito-connect-dialog";
import {
  INTERVAL_HOURS, type HitobitoConflict, type HitobitoConflictPage, type HitobitoOptions, type ResolveAction, type ResolveResult,
} from "./hitobito-shared";

// Dialoge einer bestehenden hitobito-Verbindung: offene Entscheidungen (Konflikte, Austritte mit
// Login, Zuordnungen), Einstellungen (Name, Intervall, Pausieren, Token ersetzen, Ignorierte wieder
// aufnehmen) und Trennen ohne Löschen. Backend: routes/hitobito_sources.py, external_sources.py.

const PAGE = 200;
const DATE_FIELDS = new Set(["joined_at", "left_at"]);

function valueText(field: string, value: string | null, empty: string): string {
  if (!value) return empty;
  return DATE_FIELDS.has(field) ? formatDate(value) : value;
}

export function HitobitoConflictsDialog({ connection, onClose, onChanged }: {
  connection: ExternalConnection; onClose: () => void; onChanged: (connection: ExternalConnection) => void;
}) {
  const t = useTranslations("tenantSettings.externalSources.hitobito");
  // Name der Datenbank dieser Verbindung (MiData, jubla.db, cevi.db bzw. Verbindungsname)
  const source = useConnectionSourceName()(connection);
  const errorText = useHitobitoErrorText(source);
  const [page, setPage] = useState<HitobitoConflictPage | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: "error" | "success" | "warning"; text: string } | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      setPage(await browserApiFetch<HitobitoConflictPage>(`/api/integrations/hitobito/connections/${connection.id}/conflicts?limit=${PAGE}`));
    } catch (caught) {
      const text = errorText(caught, t("conflicts.loadError"));
      // Noch keine Liste: Fehler an ihrer Stelle (mit «Erneut laden»); sonst als Banner darüber
      setLoadError(text);
      setMessage({ tone: "error", text });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- errorText/t sind stabil genug
  }, [connection.id]);

  useEffect(() => { void load(); }, [load]);

  async function resolve(ids: string[], action: ResolveAction, participantId: string | null = null) {
    if (busy || ids.length === 0) return;
    setBusy(true);
    setMessage(null);
    try {
      const result = await browserApiFetch<ResolveResult>(`/api/integrations/hitobito/connections/${connection.id}/conflicts/resolve`, {
        method: "POST", body: JSON.stringify({ ids, action, participant_id: participantId }),
      });
      onChanged(result.connection);
      setSelected([]);
      if (result.failed) {
        const code = result.codes.find((entry) => !["taken", "requested", "unlinked", "linked", "created", "ignored"].includes(entry));
        setMessage({ tone: "warning", text: t("conflicts.partly", { resolved: result.resolved, failed: result.failed, reason: code ? t(`conflicts.reasons.${code === "access_manage_required" ? code : "other"}`) : "" }) });
      } else {
        setMessage({ tone: "success", text: t("conflicts.resolved", { count: result.resolved }) });
      }
      await load();
    } catch (caught) {
      setMessage({ tone: "error", text: errorText(caught, t("conflicts.resolveError")) });
    } finally {
      setBusy(false);
    }
  }

  const fieldRows = (page?.items ?? []).filter((item) => item.kind !== "match");
  const matchRows = (page?.items ?? []).filter((item) => item.kind === "match");
  const empty = t("conflicts.empty");
  // Ohne offene Entscheidungen (und beim Laden) passt sich der Dialog dem Inhalt an statt fest 760px hoch zu sein.
  const settled = page === null || page.items.length === 0;

  return (
    <Modal open size="wide" className={`hitobito-conflicts${settled ? " is-settled" : ""}`} title={t("conflicts.title", { name: connection.display_name })} description={t("conflicts.description")} onClose={onClose}>
      <div className="hitobito-conflicts-body section-stack">
        {message && !(page === null && loadError) ? <StatusBanner tone={message.tone} message={message.text} /> : null}
        {page === null ? <LoadState failed={loadError} onRetry={() => void load()} loadingLabel={t("conflicts.loading")} /> : null}
        {page !== null && page.items.length === 0 ? (
          <EmptyState className="hitobito-conflicts-empty" title={t("conflicts.noneTitle")} description={t("conflicts.noneText", { source })} />
        ) : null}
        {matchRows.length ? (
          <section className="external-sources-block" aria-labelledby={`hito-match-${connection.id}`}>
            <h3 className="external-sources-block-title" id={`hito-match-${connection.id}`}>{t("conflicts.matchTitle", { count: matchRows.length })}</h3>
            <DataTable columns={[t("conflicts.columns.hitobito", { source }), t("conflicts.columns.suggestion"), t("conflicts.columns.actions")]} className="external-sources-mini-table hitobito-match-table">
              {matchRows.map((item) => (
                <tr key={item.id}>
                  <td>
                    <span className="external-sources-cell-text">
                      <strong>{item.external_name ?? "–"}</strong>
                      {item.shared_email ? <Badge variant="warning">{t("preview.sharedEmail")}</Badge> : null}
                    </span>
                  </td>
                  <td>{item.candidate ? item.candidate.display_name : <span className="muted">{t("conflicts.noCandidate")}</span>}</td>
                  <td>
                    <span className="hitobito-row-actions">
                      {item.candidate ? (
                        <button type="button" className="button-secondary" disabled={busy} onClick={() => void resolve([item.id], "link", item.candidate!.id)}>
                          {t("conflicts.linkWith", { name: item.candidate.display_name })}
                        </button>
                      ) : null}
                      <button type="button" className="button-secondary" disabled={busy} onClick={() => void resolve([item.id], "create")}>{t("conflicts.create")}</button>
                      <button type="button" className="button-ghost" disabled={busy} onClick={() => void resolve([item.id], "ignore")}>{t("conflicts.ignore")}</button>
                    </span>
                  </td>
                </tr>
              ))}
            </DataTable>
          </section>
        ) : null}
        {fieldRows.length ? (
          <section className="external-sources-block" aria-labelledby={`hito-fields-${connection.id}`}>
            <h3 className="external-sources-block-title" id={`hito-fields-${connection.id}`}>{t("conflicts.fieldTitle", { count: fieldRows.length })}</h3>
            <div className="hitobito-bulk-actions">
              <span className="muted">{t("conflicts.selected", { count: selected.length })}</span>
              <button type="button" className="button-secondary" disabled={busy || selected.length === 0} onClick={() => void resolve(selected, "take")}>{t("conflicts.take", { source })}</button>
            </div>
            <DataTable
              columns={[
                { key: "select", label: t("conflicts.columns.select"), header: <span className="visually-hidden">{t("conflicts.columns.select")}</span> },
                { key: "person", label: t("conflicts.columns.person") },
                { key: "field", label: t("conflicts.columns.field") },
                { key: "hocx", label: t("conflicts.columns.hocx") },
                { key: "hitobito", label: t("conflicts.columns.hitobito", { source }) },
                { key: "actions", label: t("conflicts.columns.actions") },
              ]}
              className="external-sources-mini-table"
            >
              {fieldRows.map((item: HitobitoConflict) => {
                const person = item.person?.display_name ?? "–";
                const fieldLabel = t(`conflicts.kinds.${item.kind}`, { field: t(`fields.${item.field}`) });
                return (
                  <tr key={item.id}>
                    <td>
                      <input
                        type="checkbox" aria-label={t("conflicts.selectRow", { name: person, field: fieldLabel })}
                        checked={selected.includes(item.id)} disabled={busy}
                        onChange={(event) => setSelected((current) => event.target.checked ? [...current, item.id] : current.filter((id) => id !== item.id))}
                      />
                    </td>
                    <td>{person}{item.person?.has_login ? <> <Badge variant="info">{t("conflicts.login")}</Badge></> : null}</td>
                    <td>{fieldLabel}</td>
                    <td>{valueText(item.field, item.hocx_value, empty)}</td>
                    <td>{valueText(item.field, item.external_value, empty)}</td>
                    <td>
                      <span className="hitobito-row-actions">
                        <button type="button" className="button-secondary" disabled={busy} onClick={() => void resolve([item.id], "take")}>{t(`conflicts.takeKind.${item.kind}`)}</button>
                        {item.kind === "email_login" ? (
                          <button type="button" className="button-ghost" disabled={busy} onClick={() => void resolve([item.id], "ignore")}>{t("conflicts.ignoreSuggestion")}</button>
                        ) : null}
                        <button type="button" className="button-ghost" disabled={busy} onClick={() => void resolve([item.id], "unlink")}>{t("conflicts.unlink")}</button>
                      </span>
                    </td>
                  </tr>
                );
              })}
            </DataTable>
            <p className="field-help">{t("conflicts.ownershipHint", { source })}</p>
          </section>
        ) : null}
      </div>
    </Modal>
  );
}

export function HitobitoEditDialog({ connection, onClose, onSaved }: {
  connection: ExternalConnection; onClose: () => void; onSaved: (connection: ExternalConnection) => void;
}) {
  const t = useTranslations("tenantSettings.externalSources.hitobito");
  // Name der Datenbank dieser Verbindung (MiData, jubla.db, cevi.db bzw. Verbindungsname)
  const source = useConnectionSourceName()(connection);
  const errorText = useHitobitoErrorText(source);
  const formId = useId();
  const intervalLabel = useId();
  const [name, setName] = useState(connection.display_name);
  const [hours, setHours] = useState(Math.max(6, Math.min(24, Math.round(connection.sync_interval_minutes / 60))));
  const [paused, setPaused] = useState(connection.status === "paused");
  const [token, setToken] = useState("");
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const layerName = useId();
  // Auswahl ändern: Optionen mit dem gespeicherten Token laden (nur auf Wunsch, ein Abruf bei hitobito)
  const [options, setOptions] = useState<HitobitoOptions | null>(null);
  const [groupIds, setGroupIds] = useState<string[]>(connection.people?.group_ids ?? []);
  const [roleTypes, setRoleTypes] = useState<string[]>(connection.people?.role_types ?? []);
  const needsToken = connection.status === "needs_reauth" || !connection.has_stored_password;
  const tokenValid = /^[A-Za-z0-9_-]{20,200}$/.test(token.trim());
  const sameSet = (a: string[], b: string[]) => a.length === b.length && a.every((item) => b.includes(item));
  const selectionChanged = options !== null
    && (!sameSet(groupIds, connection.people?.group_ids ?? []) || !sameSet(roleTypes, connection.people?.role_types ?? []));
  const ready = name.trim().length > 0 && (token.length === 0 || (tokenValid && consent)) && (!needsToken || tokenValid)
    && (options === null || (groupIds.length > 0 && roleTypes.length > 0));

  async function loadSelection() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const data = await browserApiFetch<HitobitoOptions>(`/api/integrations/hitobito/connections/${connection.id}/options`, { timeoutMs: 90_000 });
      // Ebene bleibt; nur Gruppen und Rollen dieser Ebene sind wählbar
      const layer = data.layers.filter((entry) => entry.id === (connection.people?.layer_group_id ?? data.layer_group_id));
      setOptions({ ...data, layers: layer });
      const groups = new Set(data.groups.filter((group) => group.selectable).map((group) => group.id));
      const types = new Set(data.role_types.filter((row) => row.selectable).map((row) => row.type));
      setGroupIds((current) => current.filter((id) => groups.has(id)));
      setRoleTypes((current) => current.filter((type) => types.has(type)));
    } catch (caught) {
      setError(errorText(caught, t("edit.error")));
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    if (busy || !ready) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await browserApiFetch<ExternalConnection>(`/api/integrations/hitobito/connections/${connection.id}`, {
        method: "PATCH", timeoutMs: 90_000,
        body: JSON.stringify({
          display_name: name.trim(), sync_interval_minutes: hours * 60, paused: needsToken ? null : paused,
          token: token ? token.trim() : null, consent: token ? consent : false,
          selection: selectionChanged && connection.people?.layer_group_id
            ? { layer_group_id: connection.people.layer_group_id, group_ids: groupIds, role_types: roleTypes } : null,
        }),
      });
      setToken("");
      onSaved(updated);
    } catch (caught) {
      setError(errorText(caught, t("edit.error")));
    } finally {
      setBusy(false);
    }
  }

  async function resetIgnored() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      onSaved(await browserApiFetch<ExternalConnection>(`/api/integrations/hitobito/connections/${connection.id}/ignored/reset`, { method: "POST" }));
    } catch (caught) {
      setError(errorText(caught, t("edit.error")));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open title={t("edit.title", { name: connection.display_name })} description={t("edit.description")} onClose={onClose}
      footer={
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("wizard.cancel")}</button>
          <button type="submit" form={formId} className="button-primary" disabled={busy || !ready}>{busy ? t("wizard.working") : t("edit.save")}</button>
        </div>
      }
    >
      <form id={formId} className="section-stack" onSubmit={(event) => { event.preventDefault(); void save(); }}>
        {needsToken ? <StatusBanner tone="warning" message={t("edit.needsToken")} /> : null}
        <label className="field-stack">
          <span className="field-label">{t("form.name")}</span>
          <input type="text" value={name} onChange={(event) => setName(event.target.value)} maxLength={200} disabled={busy} />
        </label>
        <div className="field-stack">
          <span className="field-label" id={intervalLabel}>{t("form.interval")}</span>
          <SegmentedControl
            aria-labelledby={intervalLabel} value={String(hours)} onChange={(value) => setHours(Number(value))}
            options={INTERVAL_HOURS.map((value) => ({ value: String(value), label: t("form.intervalHours", { hours: value }), disabled: busy }))}
          />
        </div>
        {!needsToken ? <Switch checked={paused} onChange={setPaused} disabled={busy} label={t("edit.paused")} help={t("edit.pausedHelp")} /> : null}
        <label className="field-stack">
          <span className="field-label">{needsToken ? t("form.token") : t("edit.newToken")}</span>
          <input type="password" value={token} onChange={(event) => setToken(event.target.value)} autoComplete="off" spellCheck={false} maxLength={200} disabled={busy} />
          <span className="field-help">{t("edit.tokenHelp", { source })}</span>
        </label>
        {token ? (
          <label className={`external-sources-choice${consent ? " is-checked" : ""}`}>
            <input type="checkbox" checked={consent} onChange={(event) => setConsent(event.target.checked)} disabled={busy} />
            <span className="external-sources-choice-text">
              <span className="external-sources-choice-title">{t("form.consent")}</span>
              <span className="external-sources-choice-description">{t("form.consentHint", { source })}</span>
            </span>
          </label>
        ) : null}
        <section className="external-sources-block" aria-labelledby={`${formId}-selection`}>
          <h3 className="external-sources-block-title" id={`${formId}-selection`}>{t("edit.selectionTitle")}</h3>
          {options === null ? (
            <>
              <p className="muted">{t("edit.selectionValue", { groups: groupIds.length, roles: roleTypes.length })}</p>
              <button type="button" className="button-secondary" onClick={() => void loadSelection()} disabled={busy || needsToken}>{t("edit.selectionChange")}</button>
            </>
          ) : (
            <>
              <SelectionFields
                options={options} groupIds={groupIds} roleTypes={roleTypes} busy={busy} layerName={layerName}
                onGroups={setGroupIds} onRoleTypes={setRoleTypes} onLayer={() => undefined}
              />
              <span className="field-help">{t("edit.selectionHelp")}</span>
            </>
          )}
        </section>
        {connection.people?.ignored ? (
          <div className="external-sources-callout">
            <strong>{t("edit.ignoredTitle", { count: connection.people.ignored })}</strong>
            <span>{t("edit.ignoredText")}</span>
            <button type="button" className="button-secondary" onClick={() => void resetIgnored()} disabled={busy}>{t("edit.ignoredReset")}</button>
          </div>
        ) : null}
        {error ? <StatusBanner tone="error" message={error} /> : null}
      </form>
    </Modal>
  );
}

export function HitobitoDeleteDialog({ connection, onClose, onDone }: { connection: ExternalConnection; onClose: () => void; onDone: () => void }) {
  const t = useTranslations("tenantSettings.externalSources.hitobito");
  // Name der Datenbank dieser Verbindung (MiData, jubla.db, cevi.db bzw. Verbindungsname)
  const source = useConnectionSourceName()(connection);
  const errorText = useHitobitoErrorText(source);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await browserApiFetch<null>(`/api/integrations/connections/${connection.id}`, { method: "DELETE" });
      onDone();
    } catch (caught) {
      setError(errorText(caught, t("disconnect.error")));
      setBusy(false);
    }
  }

  return (
    <Modal open title={t("disconnect.title", { name: connection.display_name })} description={t("disconnect.description", { source })} onClose={onClose}>
      <div className="section-stack">
        <StatusBanner tone="neutral" message={t("disconnect.keep", { count: connection.people?.linked ?? 0 })} />
        <p className="muted">{t("disconnect.token", { source })}</p>
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("wizard.cancel")}</button>
          <button type="button" className="button-danger" onClick={() => void submit()} disabled={busy}>{busy ? t("wizard.working") : t("disconnect.confirm")}</button>
        </div>
      </div>
    </Modal>
  );
}
