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
import type { CircleRead, CircleSourceRead, MatrixOptions, MatrixPreview, TemplateSummary } from "@/types/api";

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

function MatrixPreviewSummary({ preview }: { preview: MatrixPreview }) {
  const t = useTranslations("readingCircles");
  if (!preview.protocol_number) return <p className="field-help" aria-live="polite">{t("matrix.noClosedProtocol")}</p>;
  if (preview.missing) return <StatusBanner tone="warning" message={t("matrix.missingInProtocol", { number: preview.protocol_number })} />;
  const parts = [t("matrix.previewPeople", { count: preview.people_count, number: preview.protocol_number, date: formatDate(preview.protocol_date ?? "") })];
  if (preview.lacks_read_count) parts.push(t("source.previewLacksRead", { count: preview.lacks_read_count }));
  if (preview.lacks_login_count) parts.push(t("source.previewLacksLogin", { count: preview.lacks_login_count }));
  return (
    <>
      <p className="field-help" data-testid="circle-matrix-preview" aria-live="polite">{parts.join(" · ")}</p>
      {preview.list_editor_count > 0 ? <StatusBanner tone="warning" message={t("matrix.editorsWarning", { count: preview.list_editor_count })} /> : null}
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
};

/** Vorlage → Matrix-Zeile (→ Spalte). */
function MatrixPicker({ draft, onChange, disabled = false, withColumn, idPrefix }: PickerProps) {
  const t = useTranslations("readingCircles");
  const templates = useTemplates(true);
  const { rows, loading } = useRowOptions(draft.templateId);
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
        <span className="field-help">{t("matrix.rowHelp")}</span>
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
};

/** Felder «Mitglieder aus Matrix» im Kreis-Dialog (ein Kreis ← Zeile). */
export function MatrixSourceFields({ circle, draft, onChange, disabled = false }: FieldsProps) {
  const t = useTranslations("readingCircles");
  const request = matrixDraftComplete(draft) ? { kind: "matrix_row", circle_id: circle?.id ?? null, ...matrixBody(draft) } : null;
  const { preview, failed, loading } = useMatrixPreview(request);
  const source = circle?.source && circle.source.kind === "matrix_row" ? circle.source : null;
  return (
    <div className="grid" data-testid="circle-matrix-fields">
      <MatrixPicker draft={draft} onChange={onChange} disabled={disabled} withColumn idPrefix="circle-matrix" />
      {failed ? <StatusBanner tone="error" message={failed} /> : null}
      {preview ? <MatrixPreviewSummary preview={preview} /> : null}
      {!preview && loading ? <p className="field-help">{t("source.previewLoading")}</p> : null}
      <p className="field-help">{t("matrix.closeHint")}</p>
      {source ? <MatrixSourceStatus source={source} /> : null}
    </div>
  );
}

/** Stand der Matrix-Quelle: geltendes Protokoll, wartender Abgleich, Block fehlt. */
export function MatrixSourceStatus({ source }: { source: CircleSourceRead }) {
  const t = useTranslations("readingCircles");
  return (
    <>
      {source.source_protocol_number ? (
        <span className="field-help">{t("matrix.currentState", { number: source.source_protocol_number, date: formatDate(source.source_protocol_date ?? "") })}</span>
      ) : null}
      {source.pending_protocol_number ? <StatusBanner tone="warning" message={t("matrix.pending", { number: source.pending_protocol_number })} /> : null}
      {source.missing_in_protocol ? <StatusBanner tone="warning" message={t("matrix.missingInLatest")} /> : null}
    </>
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

/** «Kreise aus Matrix»: je Spalte ein Kreis (Name = Spaltentitel). */
export function CircleMatrixSetDialog({ open, onClose, onCreated }: SetDialogProps) {
  const t = useTranslations("readingCircles");
  const showToast = useToast();
  const empty: MatrixDraft = { templateId: null, templateElementId: null, blockKey: null, rowId: null, columnId: null };
  const [draft, setDraft] = useState<MatrixDraft>(empty);
  const [busy, setBusy] = useState(false);
  const request = useMemo(
    () => (open && matrixDraftComplete(draft) ? { kind: "matrix_columns", ...matrixBody({ ...draft, columnId: null }) } : null),
    [open, draft],
  );
  const { preview, failed, loading } = useMatrixPreview(request);

  function close() {
    setDraft(empty);
    onClose();
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!request) return;
    setBusy(true);
    try {
      const { template_element_id, block_key, row_id } = matrixBody(draft);
      const source = await browserApiFetch<CircleSourceRead>("/api/reading-circle-sources/matrix", {
        method: "POST",
        body: JSON.stringify({ template_element_id, block_key, row_id }),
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

  return (
    <Modal open={open} onClose={close} title={t("matrix.setTitle")} description={t("matrix.setDescription")} size="wide">
      <ModalSaveForm className="grid" onSubmit={submit}>
        {open ? <MatrixPicker draft={draft} onChange={setDraft} disabled={busy} withColumn={false} idPrefix="circle-matrix-set" /> : null}
        {failed ? <StatusBanner tone="error" message={failed} /> : null}
        {loading && !preview ? <p className="field-help">{t("source.previewLoading")}</p> : null}
        {preview ? (
          <>
            <MatrixPreviewSummary preview={preview} />
            <DataTable columns={[t("set.columns.circle"), t("set.columns.people")]} emptyMessage={t("matrix.setEmpty")}>
              {preview.circles.map((item, index) => (
                <tr key={item.column_id ?? index}>
                  <td>{item.name}</td>
                  <td>{item.people.map((person) => person.display_name).join(", ") || t("noMembers")}</td>
                </tr>
              ))}
            </DataTable>
          </>
        ) : null}
        <p className="field-help">{t("matrix.closeHint")}</p>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={close}>{t("form.cancel")}</button>
          <button data-modal-save type="submit" className="button-primary" disabled={busy || !request}>
            {t("matrix.setSubmit")}
          </button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}
