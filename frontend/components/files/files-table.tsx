"use client";

import { useTranslations } from "next-intl";

import { FileTypeIcon } from "./file-type-icon";
import { TextStatusBadge, textStatusOf } from "./text-status";
import { DOCUMENT_BADGE_VARIANT, documentBadgeKey } from "./document-panel";
import { SOURCE_BADGE_VARIANT, SOURCE_KEY } from "./file-detail-modal";
import { ActionIcon } from "@/components/ui/action-icons";
import { ActionMenu, type ActionMenuItem } from "@/components/ui/action-menu";
import { fileDisplay } from "@/lib/files/display";
import { ClassificationBadge } from "@/components/ui/classification-badge";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { browserApiBaseUrl } from "@/lib/api/client";
import { formatDate, formatFileSize } from "@/lib/utils/format";
import { FileOverviewItem } from "@/types/api";

export function FilesTable({
  items,
  onOpenDetail,
  onNavigate,
  onShare,
  actionsFor,
  selection,
}: {
  items: FileOverviewItem[];
  onOpenDetail: (item: FileOverviewItem) => void;
  onNavigate: (href: string) => void;
  /** Fehlt ohne sharing.public bzw. Abo «Fotos teilen»: kein Teilen-Knopf. */
  onShare?: (item: FileOverviewItem) => void;
  actionsFor: (item: FileOverviewItem) => ActionMenuItem[];
  /** Mehrfachauswahl (files.manage): Kästchen je Zeile und «alle geladenen» im Kopf. */
  selection?: { selected: Set<string>; onToggle: (id: string) => void; onToggleAll: () => void };
}) {
  const t = useTranslations("files");
  const allSelected = selection !== undefined && items.length > 0 && items.every((item) => selection.selected.has(item.id));
  const selectColumn = selection
    ? [{
        key: "select",
        label: t("table.selectAll"),
        header: (
          <input
            type="checkbox"
            className="files-table-select"
            checked={allSelected}
            onChange={selection.onToggleAll}
            aria-label={t("table.selectAll")}
          />
        ),
      }]
    : [];
  return (
    <DataTable
      className={`files-data-table${selection ? " files-data-table-selectable" : ""}`}
      columns={[...selectColumn, t("table.columnName"), t("table.columnText"), t("table.columnSource"), t("table.columnReference"), { key: "uploaded", label: t("table.columnUploaded") }, { key: "size", label: t("table.columnSize"), numeric: true }, ""]}
      emptyMessage={t("table.empty")}
    >
      {items.map((item) => {
        // PDF-Ansicht vor dem Word-Original: Name, Symbol und Öffnen zeigen das PDF
        const display = fileDisplay(item);
        return (
          <tr key={item.id} className={`table-row-clickable${selection?.selected.has(item.id) ? " files-table-row-selected" : ""}`} onClick={() => onOpenDetail(item)}>
            {selection ? (
              <td className="files-table-select-cell" onClick={(event) => event.stopPropagation()}>
                <input
                  type="checkbox"
                  className="files-table-select"
                  checked={selection.selected.has(item.id)}
                  onChange={() => selection.onToggle(item.id)}
                  aria-label={t("table.selectFile", { name: display.name })}
                />
              </td>
            ) : null}
            <td>
              <span className="files-table-name">
                <FileTypeIcon name={item.original_name} extension={display.extension} />
                <span className="files-table-name-text">
                  <span className="files-table-name-line">
                    <span className="files-table-filename" title={display.showsGeneratedPdf ? t("grid.originalHint", { name: item.original_name }) : display.name}>{display.name}</span>
                    {item.document && documentBadgeKey(item.document) !== "ready" && documentBadgeKey(item.document) !== "processing" ? (
                      <Badge variant={DOCUMENT_BADGE_VARIANT[documentBadgeKey(item.document)!]}>{t(`document.statusLabel.${documentBadgeKey(item.document)}`)}</Badge>
                    ) : null}
                    {item.document && item.document.version_count > 1 ? (
                      <Badge variant="neutral">{item.document.current_version_label ?? t("document.versionNumber", { number: item.document.current_version_number ?? 1 })}</Badge>
                    ) : null}
                    {item.shared_by_link ? <Badge variant="info">{t("table.sharedBadge")}</Badge> : null}
                    {/* Klassifizierung (K5): nur abweichend vom Standard «intern» */}
                    {item.classification !== undefined && item.classification !== 1 ? <ClassificationBadge level={item.classification} /> : null}
                  </span>
                  {item.document?.status === "processing" ? (
                    <span className="files-table-processing" role="status">
                      <span className="files-table-processing-spinner" aria-hidden="true" />
                      {item.document.processing_stage
                        ? t("table.processingStage", { stage: t(`table.processingStages.${item.document.processing_stage}`) })
                        : t("document.statusLabel.processing")}
                    </span>
                  ) : item.document_pending ? (
                    <span className="files-table-processing" role="status">
                      <span className="files-table-processing-spinner" aria-hidden="true" />
                      {t("grid.pdfPending")}
                    </span>
                  ) : null}
                </span>
              </span>
            </td>
            {/* Texterkennung (1.19, Design Nr. 85): Zustand, bei «nicht lesbar» mit Grund */}
            <td><TextStatusBadge status={textStatusOf(item)} /></td>
            <td><Badge variant={SOURCE_BADGE_VARIANT[item.source]}>{t(`source.${SOURCE_KEY[item.source]}`)}</Badge></td>
            <td className="files-table-ref" onClick={(event) => item.ref_href && event.stopPropagation()}>
              {item.ref_label ? (
                item.ref_href ? (
                  <button type="button" className="file-card-ref" onClick={() => onNavigate(item.ref_href!)}>
                    {item.source === "protocol_image" ? t("table.protocolRef", { label: item.ref_label }) : item.ref_label}
                  </button>
                ) : (
                  <span className="muted">{item.ref_label}</span>
                )
              ) : (
                <span className="muted">–</span>
              )}
              {item.ref_date ? <span className="muted"> · {formatDate(item.ref_date)}</span> : null}
            </td>
            <td className="num">{formatDate(item.created_at)}</td>
            <td className="num num-end">{item.file_size_bytes ? formatFileSize(item.file_size_bytes) : <span className="muted">–</span>}</td>
            <td className="files-table-actions" onClick={(event) => event.stopPropagation()}>
              <div className="files-table-actions-inner">
                {/* Bevorzugt die PDF-Darstellung; Originale gibt es in den Dokumentdetails. */}
                <a
                  href={`${browserApiBaseUrl}${display.openUrl}`}
                  target="_blank"
                  rel="noreferrer"
                  className="button-secondary button-icon"
                  aria-label={item.document?.pdf_url ? t("table.openPdf") : t("table.download")}
                  title={item.document?.pdf_url ? t("table.openPdf") : t("table.download")}
                >
                  <ActionIcon name="download" />
                </a>
                {onShare ? (
                  <button
                    type="button"
                    className="button-secondary button-icon"
                    aria-label={t("table.share")}
                    title={t("table.share")}
                    onClick={() => onShare(item)}
                  >
                    <ActionIcon name="link" />
                  </button>
                ) : null}
                <ActionMenu items={actionsFor(item)} ariaLabel={t("menu.more")} />
              </div>
            </td>
          </tr>
        );
      })}
    </DataTable>
  );
}
