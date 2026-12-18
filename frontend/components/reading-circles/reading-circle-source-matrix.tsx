"use client";

import { FormEvent, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { formatDate } from "@/lib/utils/format";
import type { CircleRead, CircleSourceRead, CircleSourceSyncResult, MatrixOptions, MatrixPreview, TemplateSummary } from "@/types/api";

/**
 * Lesekreise aus Matrizen (1.17, Paket L4; Backend `circle_source_matrix.py`):
 * - Felder «Mitglieder aus Matrix» im Kreis-Dialog: Vorlage → Matrix-Zeile → alle Spalten oder eine.
 * - Dialog «Kreise aus Matrix»: je Spalte ein Kreis.
 * Massgebend ist das jüngste abgeschlossene Protokoll der Vorlage; die Vorschau zeigt dessen Stand.
 * Binden verlangt «Lesekreise verwalten» (MFA); der Step-up-Dialog kommt über browserApiFetch.
 */

export type MatrixDraft = {
  templateId: string | null;
  templateElementId: string | null;
  blockKey: string | null;
  rowId: string | null;
  /** null = alle Spalten */
  columnId: string | null;
};

const PREVIEW_DELAY_MS = 300;

export function matrixDraftFromSource(source: CircleSourceRead | null | undefined): MatrixDraft {
  const matrix = source?.kind === "matrix_row" ? source : null;
  return {
    templateId: matrix?.template_id ?? null,
    templateElementId: matrix?.template_element_id ?? null,
    blockKey: matrix?.matrix_block_key ?? null,
    rowId: matrix?.matrix_row_id ?? null,
    columnId: matrix?.matrix_column_id ?? null,
  };
}

export function matrixDraftComplete(draft: MatrixDraft): boolean {
  return Boolean(draft.templateElementId && draft.blockKey && draft.rowId);
}

export function matrixBody(draft: MatrixDraft) {
  return { template_element_id: draft.templateElementId, block_key: draft.blockKey, row_id: draft.rowId, column_id: draft.columnId };
}

/** Herkunft «aus Matrix «Vorlage» · Zeile» als kurzer Text. */
export function matrixSourceLabel(source: CircleSourceRead, t: (key: string, values?: Record<string, string>) => string): string {
  if (source.missing || !source.template_name) return t("source.missing");
  const values = { template: source.template_name, row: source.matrix_row_label ?? "" };
  return source.kind === "matrix_columns" ? t("matrix.fromSet", values) : t("matrix.fromRow", values);
}

type RowOption = { id: string; templateElementId: string; blockKey: string; rowId: string; label: string; columns: { id: string; title: string }[] };

function useTemplates(active: boolean): TemplateSummary[] | null {
  const [templates, setTemplates] = useState<TemplateSummary[] | null>(null);
  useEffect(() => {
    if (!active || templates !== null) return;
    let alive = true;
    browserApiFetch<TemplateSummary[]>("/api/templates")
      .then((rows) => { if (alive) setTemplates(rows); })
      .catch(() => { if (alive) setTemplates([]); });
    return () => { alive = false; };
  }, [active, templates]);
  return templates;
}

function useRowOptions(templateId: string | null): { rows: RowOption[]; loading: boolean } {
  const [state, setState] = useState<{ key: string | null; rows: RowOption[] }>({ key: null, rows: [] });
  useEffect(() => {
    if (!templateId) return;
    let alive = true;
    browserApiFetch<MatrixOptions>(`/api/reading-circle-sources/matrix-options?template_id=${encodeURIComponent(templateId)}`)
      .then((options) => {
        if (!alive) return;
        const rows = options.blocks.flatMap((block) => block.rows.map((row) => ({
          id: `${block.template_element_id}:${block.block_key}:${row.id}`,
          templateElementId: block.template_element_id,
          blockKey: block.block_key,
          rowId: row.id,
          label: `${block.section} › ${block.block_title} › ${row.label}`,
          columns: block.columns,
        })));
        setState({ key: templateId, rows });
      })
      .catch(() => { if (alive) setState({ key: templateId, rows: [] }); });
    return () => { alive = false; };
  }, [templateId]);
  return { rows: state.key === templateId ? state.rows : [], loading: Boolean(templateId) && state.key !== templateId };
}

function useMatrixPreview(request: Record<string, unknown> | null) {
  const t = useTranslations("readingCircles");
  const [state, setState] = useState<{ preview: MatrixPreview | null; failed: string | null; loading: boolean }>({ preview: null, failed: null, loading: false });
  const key = request ? JSON.stringify(request) : null;
  useEffect(() => {
    if (!key) {
      setState({ preview: null, failed: null, loading: false });
      return;
    }
    let active = true;
    setState((current) => ({ ...current, loading: true }));
    const timer = window.setTimeout(() => {
      browserApiFetch<MatrixPreview>("/api/reading-circle-sources/matrix-preview", { method: "POST", body: key })
        .then((preview) => { if (active) setState({ preview, failed: null, loading: false }); })
        .catch((error) => { if (active) setState({ preview: null, failed: apiErrorMessage(error, t, "apiErrors", t("source.previewFailed")), loading: false }); });
    }, PREVIEW_DELAY_MS);
    return () => { active = false; window.clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return state;
}

/** Vorschau: genau ein Banner je Zustand (Rangfolge: Zeile fehlt, noch kein Protokoll), sonst Zahlen und Hinweis. */
function MatrixPreviewSummary({ preview, templateName }: { preview: MatrixPreview; templateName: string }) {
  const t = useTranslations("readingCircles");
  if (!preview.protocol_number) return <StatusBanner tone="info" message={t("matrix.noClosedProtocol", { template: templateName })} />;
  if (preview.missing) return <StatusBanner tone="warning" message={t("matrix.missingInProtocol", { number: preview.protocol_number })} />;
  const parts = [t("matrix.previewPeople", { count: preview.people_count, number: preview.protocol_number, date: formatDate(preview.protocol_date ?? "") })];
  if (preview.lacks_read_count) parts.push(t("source.previewLacksRead", { count: preview.lacks_read_count }));
  if (preview.lacks_login_count) parts.push(t("source.previewLacksLogin", { count: preview.lacks_login_count }));
  return (
    <>
      <p className="field-help" data-testid="circle-matrix-preview" aria-live="polite">{parts.join(" · ")}</p>
      {preview.list_editor_count > 0 ? <p className="field-help">{t("matrix.editorsHint", { count: preview.list_editor_count })}</p> : null}
    </>
  );
}

type PickerProps = {
  draft: MatrixDraft;
  onChange: (draft: MatrixDraft) => void;
  disabled?: boolean;
  /** «ein Kreis ← Zeile»: Spaltenwahl anzeigen */
  withColumn: boolean;
  idPrefix: string;
  /** Name der gewählten Vorlage (für Hinweise) */
  onTemplateName?: (name: string) => void;
};

/** Vorlage → Matrix-Zeile (→ Spalte). */
function MatrixPicker({ draft, onChange, disabled = false, withColumn, idPrefix, onTemplateName }: PickerProps) {
  const t = useTranslations("readingCircles");
  const templates = useTemplates(true);
  const { rows, loading } = useRowOptions(draft.templateId);
  const templateName = (templates ?? []).find((option) => option.id === draft.templateId)?.name ?? "";
  useEffect(() => { onTemplateName?.(templateName); }, [onTemplateName, templateName]);
  const selected = rows.find((row) => row.templateElementId === draft.templateElementId && row.blockKey === draft.blockKey && row.rowId === draft.rowId) ?? null;
  const columns = selected?.columns ?? [];
  return (
    <>
      <div className="field-stack">
        <span className="field-label" id={`${idPrefix}-template-label`}>{t("matrix.template")}</span>
        <SearchableSelect
          options={templates ?? []}
          getId={(option) => option.id}
          getLabel={(option) => option.name}
          value={draft.templateId}
          onChange={(option) => onChange({ templateId: option?.id ?? null, templateElementId: null, blockKey: null, rowId: null, columnId: null })}
          placeholder={t("matrix.templatePlaceholder")}
          disabled={disabled || templates === null}
          triggerProps={{ "aria-labelledby": `${idPrefix}-template-label` }}
        />
      </div>
      <div className="field-stack">
        <span className="field-label" id={`${idPrefix}-row-label`}>{t("matrix.row")}</span>
        <SearchableSelect
          options={rows}
          getId={(option) => option.id}
          getLabel={(option) => option.label}
          value={selected?.id ?? null}
          onChange={(option) => onChange({ ...draft, templateElementId: option?.templateElementId ?? null, blockKey: option?.blockKey ?? null, rowId: option?.rowId ?? null, columnId: null })}
          placeholder={loading ? t("source.previewLoading") : t("matrix.rowPlaceholder")}
          emptyLabel={t("matrix.noRows")}
          disabled={disabled || !draft.templateId}
          triggerProps={{ "aria-labelledby": `${idPrefix}-row-label` }}
        />
        {draft.templateId && !loading && rows.length === 0 ? <StatusBanner tone="info" message={t("matrix.noRows")} /> : <span className="field-help">{t("matrix.rowHelp")}</span>}
      </div>
      {withColumn ? (
        <div className="field-stack">
          <span className="field-label" id={`${idPrefix}-column-label`}>{t("matrix.column")}</span>
          <SearchableSelect
            options={columns}
            getId={(option) => option.id}
            getLabel={(option) => option.title || option.id}
            value={columns.some((column) => column.id === draft.columnId) ? draft.columnId : null}
            onChange={(option) => onChange({ ...draft, columnId: option?.id ?? null })}
            nullLabel={t("matrix.allColumns")}
            disabled={disabled || !selected}
            triggerProps={{ "aria-labelledby": `${idPrefix}-column-label` }}
          />
        </div>
      ) : null}
    </>
  );
}

type FieldsProps = {
  circle: CircleRead | null;
  draft: MatrixDraft;
  onChange: (draft: MatrixDraft) => void;
  disabled?: boolean;
  /** Abgleich übernommen: Kreise neu laden */
  onSynced?: () => void;
  /** «Matrix lösen»: nach Rückfrage; der Kreis behält seine Personen */
  onRelease?: () => void;
};

/** Felder «Mitglieder aus Matrix» im Kreis-Dialog (ein Kreis ← Zeile). */
export function MatrixSourceFields({ circle, draft, onChange, disabled = false, onSynced, onRelease }: FieldsProps) {
  const t = useTranslations("readingCircles");
  const request = matrixDraftComplete(draft) ? { kind: "matrix_row", circle_id: circle?.id ?? null, ...matrixBody(draft) } : null;
  const { preview, failed, loading } = useMatrixPreview(request);
  const [templateName, setTemplateName] = useState("");
  const source = circle?.source && circle.source.kind === "matrix_row" ? circle.source : null;
  // Rangfolge: ein wartender Abgleich oder eine fehlende Zeile im gebundenen Kreis geht der Vorschau vor
  const sourceBanner = source && matrixDraftComplete(draft) && (source.pending_protocol_number || source.missing_in_protocol);
  return (
    <div className="grid" data-testid="circle-matrix-fields">
      <MatrixPicker draft={draft} onChange={onChange} disabled={disabled} withColumn idPrefix="circle-matrix" onTemplateName={setTemplateName} />
      {failed ? <StatusBanner tone="error" message={failed} /> : null}
      {sourceBanner ? null : preview ? <MatrixPreviewSummary preview={preview} templateName={templateName || source?.template_name || ""} /> : null}
      {preview && !preview.missing && preview.protocol_number && sourceBanner ? (
        <p className="field-help" data-testid="circle-matrix-preview" aria-live="polite">
          {t("matrix.previewPeople", { count: preview.people_count, number: preview.protocol_number, date: formatDate(preview.protocol_date ?? "") })}
        </p>
      ) : null}
      {!preview && loading ? <p className="field-help">{t("source.previewLoading")}</p> : null}
      {matrixDraftComplete(draft) ? <p className="field-help">{t("matrix.closeHint")}</p> : null}
      {source ? <MatrixSourceStatus source={source} onSynced={onSynced} /> : null}
      {source && onRelease ? (
        <div className="table-actions table-actions-start">
          <button type="button" className="button-ghost" disabled={disabled} onClick={onRelease}>{t("matrix.releaseRow")}</button>
        </div>
      ) : null}
    </div>
  );
}

/** Stand der Matrix-Quelle: geltendes Protokoll und genau ein Banner (wartender Abgleich vor fehlender Zeile). */
export function MatrixSourceStatus({ source, onSynced }: { source: CircleSourceRead; onSynced?: () => void }) {
  const t = useTranslations("readingCircles");
  const showToast = useToast();
  const [busy, setBusy] = useState(false);
  const [applied, setApplied] = useState(false);

  async function applyPending() {
    setBusy(true);
    try {
      const result = await browserApiFetch<CircleSourceSyncResult>(`/api/reading-circle-sources/${source.id}/apply-pending`, {
        method: "POST",
        stepUpDescription: t("matrix.stepUp"),
      });
      showToast(t("source.synced", { added: result.added, removed: result.removed }), "success");
      setApplied(true);
      onSynced?.();
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("toasts.saveFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {source.source_protocol_number ? (
        <span className="field-help">{t("matrix.currentState", { number: source.source_protocol_number, date: formatDate(source.source_protocol_date ?? "") })}</span>
      ) : null}
      {source.pending_protocol_number && !applied ? (
        <>
          <StatusBanner tone="warning" message={`${t("matrix.pendingBadge")}. ${t("matrix.pending", { number: source.pending_protocol_number })}`} />
          {onSynced ? (
            <div className="table-actions table-actions-start">
              <button type="button" className="button-secondary" disabled={busy} onClick={() => void applyPending()}>{t("matrix.applyPending")}</button>
            </div>
          ) : null}
        </>
      ) : source.missing_in_protocol && !source.pending_protocol_number ? (
        <StatusBanner tone="warning" message={t("matrix.missingInLatest")} />
      ) : null}
    </>
  );
}

/** Mitglieder eines Matrix-Kreises mit Herkunft je Person («Matrix» oder «von Hand»). */
export function MatrixMembers({ circle }: { circle: CircleRead }) {
  const t = useTranslations("readingCircles");
  const people = circle.members.filter((member) => member.kind === "user");
  if (people.length === 0) return null;
  return (
    <div className="field-stack">
      <span className="field-label">{t("matrix.membersTitle", { count: people.length })}</span>
      {circle.source ? <p className="field-help">{matrixSourceLabel(circle.source, t)}</p> : null}
      <ul className="u-flex u-wrap u-gap-2" aria-label={t("matrix.membersLabel")}>
        {people.map((member) => (
          <li key={member.id} className="tag-chip">
            <span>{member.label}</span>
            <Badge variant={member.from_source ? "neutral" : "info"}>{member.from_source ? t("matrix.memberFromMatrix") : t("matrix.memberManual")}</Badge>
            {member.lacks_login ? <Badge variant="neutral">{t("source.noLogin")}</Badge> : null}
            {!member.lacks_login && member.lacks_read ? <Badge variant="warning">{t("source.noRead")}</Badge> : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Kennzeichen in der Kreisliste: wartender Abgleich. */
export function MatrixPendingBadge({ source }: { source: CircleSourceRead | null | undefined }) {
  const t = useTranslations("readingCircles");
  if (!source?.pending_protocol_number) return null;
  return <Badge variant="warning">{t("matrix.pendingBadge")}</Badge>;
}

type SetDialogProps = {
  open: boolean;
  onClose: () => void;
  onCreated: (source: CircleSourceRead) => void;
};

/** «Kreise aus Matrix»: je angehakter Spalte ein Kreis (Name = Spaltentitel; gleicher Name wie ein
 * bestehender Kreis ergibt «(2)», der bestehende bleibt unberührt). */
export function CircleMatrixSetDialog({ open, onClose, onCreated }: SetDialogProps) {
  const t = useTranslations("readingCircles");
  const showToast = useToast();
  const empty: MatrixDraft = { templateId: null, templateElementId: null, blockKey: null, rowId: null, columnId: null };
  const [draft, setDraft] = useState<MatrixDraft>(empty);
  const [busy, setBusy] = useState(false);
  const [templateName, setTemplateName] = useState("");
  const [unchecked, setUnchecked] = useState<Set<string>>(new Set());
  const [checkedTaken, setCheckedTaken] = useState<Set<string>>(new Set());
  const request = useMemo(
    () => (open && matrixDraftComplete(draft) ? { kind: "matrix_columns", ...matrixBody({ ...draft, columnId: null }) } : null),
    [open, draft],
  );
  const { preview, failed, loading } = useMatrixPreview(request);
  const columns = (preview?.circles ?? []).filter((item) => item.column_id !== null);
  // Vorab angehakt: Spalten ohne gleichnamigen Kreis; die übrigen legt man bewusst an («Name (2)»)
  const taken = new Set(columns.filter((item) => item.existing_circle_id).map((item) => item.column_id as string));
  const isChecked = (columnId: string) => (unchecked.has(columnId) ? false : taken.has(columnId) ? checkedTaken.has(columnId) : true);
  const chosen = columns.filter((item) => isChecked(item.column_id as string));
  const allChosen = chosen.length === columns.length;

  function close() {
    setDraft(empty);
    setUnchecked(new Set());
    setCheckedTaken(new Set());
    onClose();
  }

  function toggle(columnId: string, checked: boolean) {
    if (taken.has(columnId)) {
      setCheckedTaken((current) => { const next = new Set(current); if (checked) next.add(columnId); else next.delete(columnId); return next; });
    } else {
      setUnchecked((current) => { const next = new Set(current); if (checked) next.delete(columnId); else next.add(columnId); return next; });
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!request || chosen.length === 0) return;
    setBusy(true);
    try {
      const { template_element_id, block_key, row_id } = matrixBody(draft);
      const source = await browserApiFetch<CircleSourceRead>("/api/reading-circle-sources/matrix", {
        method: "POST",
        // Alle Spalten: ohne Auswahl (später dazukommende Spalten ergeben dann ebenfalls einen Kreis)
        body: JSON.stringify({ template_element_id, block_key, row_id, ...(allChosen ? {} : { column_ids: chosen.map((item) => item.column_id) }) }),
        stepUpDescription: t("matrix.stepUp"),
      });
      showToast(t("matrix.created", { count: source.circles.length }), "success");
      onCreated(source);
      close();
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("toasts.saveFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  const noColumns = Boolean(preview) && Boolean(preview?.protocol_number) && !preview?.missing && columns.length === 0;

  return (
    <Modal open={open} onClose={close} title={t("matrix.setTitle")} description={t("matrix.setDescription")} size="wide">
      <ModalSaveForm className="grid" onSubmit={submit}>
        {open ? <MatrixPicker draft={draft} onChange={setDraft} disabled={busy} withColumn={false} idPrefix="circle-matrix-set" onTemplateName={setTemplateName} /> : null}
        {failed ? <StatusBanner tone="error" message={failed} /> : null}
        {loading && !preview ? <p className="field-help">{t("source.previewLoading")}</p> : null}
        {preview ? (
          <>
            <MatrixPreviewSummary preview={preview} templateName={templateName} />
            {noColumns ? <StatusBanner tone="info" message={t("matrix.setEmpty")} /> : null}
            {columns.length > 0 ? (
              <DataTable columns={[t("set.columns.circle"), t("set.columns.people")]} emptyMessage={t("matrix.setEmpty")}>
                {columns.map((item) => {
                  const columnId = item.column_id as string;
                  return (
                    <tr key={columnId}>
                      <td>
                        <label className="checkbox-row">
                          <input type="checkbox" checked={isChecked(columnId)} disabled={busy} onChange={(event) => toggle(columnId, event.target.checked)} />
                          <span>{item.name}</span>
                        </label>
                        {item.existing_circle_id ? (
                          <span className="field-help">{t("matrix.setTaken", { name: item.name, final: item.final_name ?? item.name })}</span>
                        ) : null}
                      </td>
                      <td>{t("matrix.membersCount", { count: item.people.length })}</td>
                    </tr>
                  );
                })}
              </DataTable>
            ) : null}
          </>
        ) : null}
        <p className="field-help">{t("matrix.setNameHint")}</p>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={close}>{t(noColumns ? "form.close" : "form.cancel")}</button>
          {noColumns ? null : (
            <button data-modal-save type="submit" className="button-primary" disabled={busy || !request || chosen.length === 0}>
              {t("matrix.setSubmit", { count: chosen.length })}
            </button>
          )}
        </div>
      </ModalSaveForm>
    </Modal>
  );
}
