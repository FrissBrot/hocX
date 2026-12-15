"use client";

import { FormEvent, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { useConfirm } from "@/contexts/confirm-context";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { Select } from "@/components/ui/select";
import { optionsOf } from "@/lib/fields/field-values";
import { formatDate } from "@/lib/utils/format";
import type { CircleMember, CircleRead, CircleSourcePreview, CircleSourceRead, StructuredListDefinition } from "@/types/api";

import { type MatrixDraft, MatrixMembers, MatrixSourceFields, matrixBody, matrixDraftComplete, matrixDraftFromSource, matrixSourceLabel } from "./reading-circle-source-matrix";

/**
 * Kreise aus Listen (1.16, Paket L3; Backend L1 `circle_source_service.py`):
 * - Abschnitt «Mitglieder aus Liste» im Kreis-Dialog: ein Kreis ← Personenspalte, optional Filter
 *   «Textspalte = Wert», Vorschau («ergibt heute 7 Personen · 2 ohne Leserecht · 1 ohne Login») und
 *   Warnzeile «N Personen können diese Liste bearbeiten».
 * - Dialog «Kreise aus Gruppenliste»: je Eintrag ein Kreis (Name aus der Bezeichnungsspalte).
 * Binden, Lösen und Kreis-Sätze verlangen «Lesekreise verwalten» (MFA); eine nötige frische
 * Bestätigung fragt der Step-up-Dialog über browserApiFetch ab.
 */

export type SourceDraft = {
  enabled: boolean;
  /** Herkunft: Personenspalte einer Liste (1.16) oder Personen-Zeile einer Matrix (1.17, L4) */
  origin: "list" | "matrix";
  matrix: MatrixDraft;
  listId: string | null;
  personColumn: string | null;
  filterColumn: string | null;
  /** Art des Filters nach Spaltentyp (1.17, L3): Text, Auswahl (Wert = ID der Option), Ja/Nein («yes»/«no») */
  filterKind: FilterKind;
  filterValue: string;
  /** Beim Lösen: Personen aus der Liste als von Hand gewählte Mitglieder behalten */
  keepMembers: boolean;
};

const PERSON_TYPES = new Set(["participant", "participants"]);
type FilterKind = "text" | "choice" | "boolean";
const FILTER_KINDS = new Set<string>(["text", "choice", "boolean"]);
const PREVIEW_DELAY_MS = 300;

export function draftFromCircle(circle: CircleRead | null): SourceDraft {
  const source = circle?.source?.kind === "list_column" ? circle.source : null;
  const matrix = circle?.source?.kind === "matrix_row" ? circle.source : null;
  return {
    enabled: Boolean(source || matrix),
    origin: matrix ? "matrix" : "list",
    matrix: matrixDraftFromSource(matrix),
    listId: source?.list_id ?? null,
    personColumn: source?.person_column ?? null,
    filterColumn: source?.filter_column ?? null,
    filterKind: source?.filter_option_id ? "choice" : typeof source?.filter_bool === "boolean" ? "boolean" : "text",
    filterValue: source?.filter_option_id ?? (typeof source?.filter_bool === "boolean" ? (source.filter_bool ? "yes" : "no") : source?.filter_value ?? ""),
    keepMembers: true,
  };
}

/** Bindung vollständig (Liste + Personenspalte; Filter nur mit Spalte und Wert zusammen). */
export function draftComplete(draft: SourceDraft): boolean {
  if (!draft.enabled) return true;
  if (draft.origin === "matrix") return matrixDraftComplete(draft.matrix);
  if (!draft.listId || !draft.personColumn) return false;
  return !draft.filterColumn || draft.filterValue.trim().length > 0;
}

function bindBody(draft: SourceDraft): Record<string, unknown> {
  if (draft.origin === "matrix") return { origin: "matrix", ...matrixBody(draft.matrix) };
  const value = draft.filterValue.trim();
  if (!draft.filterColumn || !value) return { list_id: draft.listId, person_column: draft.personColumn };
  const filter = draft.filterKind === "choice" ? { filter_option_id: value }
    : draft.filterKind === "boolean" ? { filter_bool: value === "yes" }
    : { filter_value: value };
  return { list_id: draft.listId, person_column: draft.personColumn, filter_column: draft.filterColumn, ...filter };
}

/** Was beim Speichern an der Bindung zu tun ist: «bind», «unbind» oder nichts. */
export function sourceAction(circle: CircleRead | null, draft: SourceDraft): "bind" | "unbind" | null {
  const before = draftFromCircle(circle);
  if (circle?.source?.kind === "list_entries" || circle?.source?.kind === "matrix_columns") return null; // Kreis-Satz: hier nicht änderbar
  if (!draft.enabled) return before.enabled ? "unbind" : null;
  if (!before.enabled) return "bind";
  return JSON.stringify(bindBody(before)) === JSON.stringify(bindBody(draft)) ? null : "bind";
}

/** Bindung nach dem Speichern von Name/Mitgliedern anwenden; liefert den neuen Stand oder null. */
export async function applySourceDraft(circleId: string, circle: CircleRead | null, draft: SourceDraft, stepUpDescription: string): Promise<CircleRead | null> {
  const action = sourceAction(circle, draft);
  if (action === "bind" && draft.origin === "matrix") {
    return browserApiFetch<CircleRead>(`/api/reading-circles/${circleId}/matrix-source`, {
      method: "PUT",
      body: JSON.stringify(matrixBody(draft.matrix)),
      stepUpDescription,
    });
  }
  if (action === "bind") {
    return browserApiFetch<CircleRead>(`/api/reading-circles/${circleId}/source`, {
      method: "PUT",
      body: JSON.stringify(bindBody(draft)),
      stepUpDescription,
    });
  }
  if (action === "unbind") {
    return browserApiFetch<CircleRead>(`/api/reading-circles/${circleId}/source?keep_members=${draft.keepMembers ? "true" : "false"}`, {
      method: "DELETE",
      stepUpDescription,
    });
  }
  return null;
}

/** Vorschau einer Bindung, verzögert nach jeder Änderung. null = noch keine/unvollständige Auswahl. */
function useSourcePreview(request: Record<string, unknown> | null): { preview: CircleSourcePreview | null; failed: string | null; loading: boolean } {
  const t = useTranslations("readingCircles");
  const [state, setState] = useState<{ preview: CircleSourcePreview | null; failed: string | null; loading: boolean }>({ preview: null, failed: null, loading: false });
  const key = request ? JSON.stringify(request) : null;
  useEffect(() => {
    if (!key) {
      setState({ preview: null, failed: null, loading: false });
      return;
    }
    let active = true;
    setState((current) => ({ ...current, loading: true }));
    const timer = window.setTimeout(() => {
      browserApiFetch<CircleSourcePreview>("/api/reading-circle-sources/preview", { method: "POST", body: key })
        .then((preview) => { if (active) setState({ preview, failed: null, loading: false }); })
        .catch((error) => { if (active) setState({ preview: null, failed: apiErrorMessage(error, t, "apiErrors", t("source.previewFailed")), loading: false }); });
    }, PREVIEW_DELAY_MS);
    return () => { active = false; window.clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return state;
}

function PreviewSummary({ preview }: { preview: CircleSourcePreview }) {
  const t = useTranslations("readingCircles.source");
  const parts = [t("previewPeople", { count: preview.people_count })];
  if (preview.lacks_read_count) parts.push(t("previewLacksRead", { count: preview.lacks_read_count }));
  if (preview.lacks_login_count) parts.push(t("previewLacksLogin", { count: preview.lacks_login_count }));
  return (
    <>
      <p className="field-help" data-testid="circle-source-preview" aria-live="polite">{parts.join(" · ")}</p>
      {preview.list_editor_count > 0 ? (
        <StatusBanner tone="warning" message={t("editorsWarning", { count: preview.list_editor_count })} />
      ) : null}
    </>
  );
}

function listColumns(lists: StructuredListDefinition[], listId: string | null) {
  const list = lists.find((item) => item.id === listId) ?? null;
  const columns = list ? [...list.columns].sort((a, b) => a.sort_index - b.sort_index) : [];
  return {
    list,
    personColumns: columns.filter((column) => PERSON_TYPES.has(column.value_type)),
    textColumns: columns.filter((column) => column.value_type === "text"),
    filterColumns: columns.filter((column) => FILTER_KINDS.has(column.value_type)),
  };
}

/** Herkunft «aus Liste «Gruppen»» bzw. «aus Gruppenliste «Gruppen»» als kurzer Text. */
export function sourceLabel(source: CircleSourceRead, t: (key: string, values?: Record<string, string>) => string): string {
  if (source.kind === "matrix_row" || source.kind === "matrix_columns") return matrixSourceLabel(source, t);
  if (source.missing || !source.list_name) return t("source.missing");
  return source.kind === "list_entries" ? t("source.fromSet", { list: source.list_name }) : t("source.fromList", { list: source.list_name });
}

/** Personen aus der Liste (nicht einzeln änderbar), mit Kennzeichen ohne Login / ohne Leserecht. */
export function DerivedMembers({ members }: { members: CircleMember[] }) {
  const t = useTranslations("readingCircles.source");
  const derived = members.filter((member) => member.from_source);
  if (derived.length === 0) return <p className="field-help">{t("noDerived")}</p>;
  return (
    <ul className="u-flex u-wrap u-gap-2" aria-label={t("derivedLabel")}>
      {derived.map((member) => (
        <li key={member.id} className="tag-chip">
          <span>{member.label}</span>
          {member.lacks_login ? <Badge variant="neutral">{t("noLogin")}</Badge> : null}
          {!member.lacks_login && member.lacks_read ? <Badge variant="warning">{t("noRead")}</Badge> : null}
        </li>
      ))}
    </ul>
  );
}

type SectionProps = {
  circle: CircleRead | null;
  draft: SourceDraft;
  onChange: (draft: SourceDraft) => void;
  /** null: Listen nicht verfügbar (ohne «Sitzungen bearbeiten») */
  lists: StructuredListDefinition[] | null;
  disabled?: boolean;
  /** Wartenden Matrix-Abgleich übernommen: Kreise neu laden */
  onSynced?: () => void;
};

/** Abschnitt «Mitglieder aus Liste» im Kreis-Dialog. */
export function ReadingCircleSourceSection({ circle, draft, onChange, lists, disabled = false, onSynced }: SectionProps) {
  const t = useTranslations("readingCircles");
  const confirm = useConfirm();
  const setSource = circle?.source?.kind === "list_entries" || circle?.source?.kind === "matrix_columns" ? circle.source : null;
  const { list, personColumns, filterColumns } = listColumns(lists ?? [], draft.listId);
  const filterColumn = filterColumns.find((column) => column.id === draft.filterColumn) ?? null;
  const request = draft.enabled && draft.origin === "list" && draft.listId && draft.personColumn && draftComplete(draft) && !setSource
    ? { kind: "list_column", circle_id: circle?.id ?? null, ...bindBody(draft) }
    : null;
  const { preview, failed, loading } = useSourcePreview(request);
  const wasBound = draftFromCircle(circle).enabled;
  const patch = (next: Partial<SourceDraft>) => onChange({ ...draft, ...next });

  return (
    <div className="field-stack" role="group" aria-labelledby="circle-source-title" data-testid="circle-source-section">
      <span className="field-label" id="circle-source-title">{t("source.title")}</span>
      {setSource ? (
        <>
          <StatusBanner
            tone="info"
            message={setSource.kind === "matrix_columns"
              ? t("matrix.setInfo", { template: setSource.template_name ?? "" })
              : t("source.setInfo", { list: setSource.list_name ?? "" })}
          />
          {circle ? <DerivedMembers members={circle.members} /> : null}
        </>
      ) : (
        <>
          <Switch
            checked={draft.enabled}
            disabled={disabled}
            onChange={(enabled) => patch({ enabled, origin: enabled && lists === null ? "matrix" : draft.origin })}
            label={t("source.enable")}
            help={t("matrix.enableHelp")}
          />
          {draft.enabled ? (
            <SegmentedControl
              aria-label={t("matrix.originLabel")}
              options={[
                { value: "list", label: t("matrix.originList"), disabled: lists === null },
                { value: "matrix", label: t("matrix.originMatrix") },
              ]}
              value={draft.origin}
              onChange={(origin) => patch({ origin })}
            />
          ) : null}
          {draft.enabled && draft.origin === "matrix" ? (
            <>
              <MatrixSourceFields
                circle={circle}
                draft={draft.matrix}
                disabled={disabled}
                onChange={(matrix) => patch({ matrix })}
                onSynced={onSynced}
                onRelease={circle?.source?.kind === "matrix_row" ? async () => {
                  const ok = await confirm({
                    title: t("matrix.releaseRowTitle"),
                    message: t("matrix.releaseRowConfirm", { name: circle.name }),
                    confirmLabel: t("matrix.releaseRow"),
                  });
                  if (ok) patch({ enabled: false, keepMembers: true });
                } : undefined}
              />
              {circle?.source?.kind === "matrix_row" && !circle.source.missing ? <MatrixMembers circle={circle} /> : null}
            </>
          ) : draft.enabled && lists === null ? (
            <p className="field-help">{t("source.listsUnavailable")}</p>
          ) : draft.enabled ? (
            <div className="grid">
              <div className="field-stack">
                <span className="field-label" id="circle-source-list-label">{t("source.list")}</span>
                <SearchableSelect
                  options={lists ?? []}
                  getId={(option) => option.id}
                  getLabel={(option) => option.name}
                  value={list ? list.id : null}
                  onChange={(option) => patch({ listId: option?.id ?? null, personColumn: null, filterColumn: null, filterKind: "text", filterValue: "" })}
                  placeholder={t("source.listPlaceholder")}
                  disabled={disabled || lists === null}
                  triggerProps={{ "aria-labelledby": "circle-source-list-label" }}
                />
              </div>
              <div className="field-stack">
                <span className="field-label" id="circle-source-person-label">{t("source.personColumn")}</span>
                <SearchableSelect
                  options={personColumns}
                  getId={(option) => option.id}
                  getLabel={(option) => option.title}
                  value={personColumns.some((column) => column.id === draft.personColumn) ? draft.personColumn : null}
                  onChange={(option) => patch({ personColumn: option?.id ?? null })}
                  placeholder={t("source.personColumnPlaceholder")}
                  emptyLabel={t("source.noPersonColumns")}
                  disabled={disabled || !list}
                  triggerProps={{ "aria-labelledby": "circle-source-person-label" }}
                />
              </div>
              <div className="field-stack">
                <span className="field-label" id="circle-source-filter-label">{t("source.filterColumn")}</span>
                <SearchableSelect
                  options={filterColumns}
                  getId={(option) => option.id}
                  getLabel={(option) => option.title}
                  value={filterColumn ? filterColumn.id : null}
                  onChange={(option) => patch({
                    filterColumn: option?.id ?? null,
                    filterKind: option && FILTER_KINDS.has(option.value_type) ? (option.value_type as FilterKind) : "text",
                    filterValue: option && option.value_type === filterColumn?.value_type ? draft.filterValue : "",
                  })}
                  nullLabel={t("source.noFilter")}
                  disabled={disabled || !list || filterColumns.length === 0}
                  triggerProps={{ "aria-labelledby": "circle-source-filter-label" }}
                />
              </div>
              {draft.filterColumn && filterColumn?.value_type === "choice" ? (
                <label className="field-stack">
                  <span className="field-label">{t("source.filterOption")}</span>
                  <Select value={draft.filterValue} disabled={disabled} onChange={(event) => patch({ filterValue: event.target.value })}>
                    <option value="">{t("source.filterChoose")}</option>
                    {optionsOf(filterColumn).map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
                  </Select>
                  <span className="field-help">{t("source.filterOptionHelp")}</span>
                </label>
              ) : draft.filterColumn && filterColumn?.value_type === "boolean" ? (
                <label className="field-stack">
                  <span className="field-label">{t("source.filterBool")}</span>
                  <Select value={draft.filterValue} disabled={disabled} onChange={(event) => patch({ filterValue: event.target.value })}>
                    <option value="">{t("source.filterChoose")}</option>
                    <option value="yes">{t("source.filterYes")}</option>
                    <option value="no">{t("source.filterNo")}</option>
                  </Select>
                </label>
              ) : draft.filterColumn ? (
                <label className="field-stack">
                  <span className="field-label">{t("source.filterValue")}</span>
                  <input
                    value={draft.filterValue}
                    maxLength={200}
                    disabled={disabled}
                    onChange={(event) => patch({ filterValue: event.target.value })}
                  />
                  <span className="field-help">{t("source.filterHelp")}</span>
                </label>
              ) : null}
              {failed ? <StatusBanner tone="error" message={failed} /> : null}
              {preview ? <PreviewSummary preview={preview} /> : null}
              {!preview && loading ? <p className="field-help">{t("source.previewLoading")}</p> : null}
              {circle?.source && !circle.source.missing ? (
                <div className="field-stack">
                  <span className="field-label">{t("source.derivedTitle")}</span>
                  <DerivedMembers members={circle.members} />
                  {circle.source.last_synced_at ? (
                    <span className="field-help">{t("source.lastSynced", { date: formatDate(circle.source.last_synced_at) })}</span>
                  ) : null}
                </div>
              ) : null}
              {circle?.source?.missing ? <StatusBanner tone="warning" message={t("source.missing")} /> : null}
              {circle?.source?.filter_missing ? <StatusBanner tone="warning" message={t("source.filterMissing")} /> : null}
            </div>
          ) : wasBound ? (
            <label className="checkbox-row">
              <input type="checkbox" checked={draft.keepMembers} disabled={disabled} onChange={(event) => patch({ keepMembers: event.target.checked })} />
              <span>{t("source.keepMembers")}</span>
            </label>
          ) : null}
        </>
      )}
    </div>
  );
}

type SetDialogProps = {
  open: boolean;
  onClose: () => void;
  lists: StructuredListDefinition[];
  onCreated: (source: CircleSourceRead) => void;
};

/** «Kreise aus Gruppenliste»: je Eintrag ein Kreis, Name aus der Bezeichnungsspalte. */
export function CircleSetDialog({ open, onClose, lists, onCreated }: SetDialogProps) {
  const t = useTranslations("readingCircles");
  const showToast = useToast();
  const [listId, setListId] = useState<string | null>(null);
  const [labelColumn, setLabelColumn] = useState<string | null>(null);
  const [personColumn, setPersonColumn] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const groupLists = useMemo(() => [...lists].sort((a, b) => Number(b.is_group_source ?? false) - Number(a.is_group_source ?? false) || a.name.localeCompare(b.name)), [lists]);
  const { list, personColumns, textColumns } = listColumns(lists, listId);
  const request = list && labelColumn && personColumn ? { kind: "list_entries", list_id: list.id, label_column: labelColumn, person_column: personColumn } : null;
  const { preview, failed, loading } = useSourcePreview(open ? request : null);

  function chooseList(next: StructuredListDefinition | null) {
    setListId(next?.id ?? null);
    const cols = listColumns(lists, next?.id ?? null);
    // Rollen der Liste als Vorgabe: Bezeichnung und erste Personenspalte
    setLabelColumn(next?.label_column_id && cols.textColumns.some((c) => c.id === next.label_column_id) ? next.label_column_id : cols.textColumns[0]?.id ?? null);
    setPersonColumn(cols.personColumns.find((c) => c.value_type === "participants")?.id ?? cols.personColumns[0]?.id ?? null);
  }

  function close() {
    setListId(null);
    setLabelColumn(null);
    setPersonColumn(null);
    onClose();
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!request) return;
    setBusy(true);
    try {
      const source = await browserApiFetch<CircleSourceRead>("/api/reading-circle-sources", {
        method: "POST",
        body: JSON.stringify({ list_id: request.list_id, label_column: request.label_column, person_column: request.person_column }),
        stepUpDescription: t("set.stepUp"),
      });
      showToast(t("set.created", { count: source.circles.length }), "success");
      onCreated(source);
      close();
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("toasts.saveFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open={open} onClose={close} title={t("set.title")} description={t("set.description")} size="wide">
      <ModalSaveForm className="grid" onSubmit={submit}>
        <div className="field-stack">
          <span className="field-label" id="circle-set-list-label">{t("source.list")}</span>
          <SearchableSelect
            options={groupLists}
            getId={(option) => option.id}
            getLabel={(option) => (option.is_group_source ? t("set.groupListOption", { name: option.name }) : option.name)}
            value={listId}
            onChange={chooseList}
            placeholder={t("source.listPlaceholder")}
            triggerProps={{ "aria-labelledby": "circle-set-list-label" }}
          />
        </div>
        <div className="field-stack">
          <span className="field-label" id="circle-set-label-label">{t("set.labelColumn")}</span>
          <SearchableSelect
            options={textColumns}
            getId={(option) => option.id}
            getLabel={(option) => option.title}
            value={labelColumn}
            onChange={(option) => setLabelColumn(option?.id ?? null)}
            placeholder={t("set.labelColumnPlaceholder")}
            disabled={!list}
            triggerProps={{ "aria-labelledby": "circle-set-label-label" }}
          />
        </div>
        <div className="field-stack">
          <span className="field-label" id="circle-set-person-label">{t("source.personColumn")}</span>
          <SearchableSelect
            options={personColumns}
            getId={(option) => option.id}
            getLabel={(option) => option.title}
            value={personColumn}
            onChange={(option) => setPersonColumn(option?.id ?? null)}
            placeholder={t("source.personColumnPlaceholder")}
            emptyLabel={t("source.noPersonColumns")}
            disabled={!list}
            triggerProps={{ "aria-labelledby": "circle-set-person-label" }}
          />
        </div>
        {failed ? <StatusBanner tone="error" message={failed} /> : null}
        {loading && !preview ? <p className="field-help">{t("source.previewLoading")}</p> : null}
        {preview ? (
          <>
            <PreviewSummary preview={preview} />
            <DataTable
              columns={[t("set.columns.circle"), t("set.columns.people"), t("set.columns.status")]}
              emptyMessage={t("set.empty")}
            >
              {preview.circles.map((item, index) => (
                <tr key={item.entry_id ?? index}>
                  <td>{item.name}</td>
                  <td>{item.people.map((person) => person.display_name).join(", ") || t("noMembers")}</td>
                  <td>
                    <Badge variant={item.existing_circle_id ? "neutral" : "info"}>
                      {item.existing_circle_id ? t("set.existing") : t("set.new")}
                    </Badge>
                  </td>
                </tr>
              ))}
            </DataTable>
          </>
        ) : null}
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={close}>{t("form.cancel")}</button>
          <button data-modal-save type="submit" className="button-primary" disabled={busy || !preview || preview.circles.length === 0}>
            {t("set.submit", { count: preview?.circles.length ?? 0 })}
          </button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}
