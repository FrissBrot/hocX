"use client";

// Verbindliche Vorschau: rendert den aktuellen (ungespeicherten) Stand mit der echten
// Typst-Engine. Entprellt, veraltete Anfragen werden abgebrochen, Ergebnisse gecacht.
// Umschaltbar zwischen Beispielinhalten und echten Daten (mit gewähltem Protokoll, soweit der
// Benutzer Zugriff hat). Hinweis-Panel (Studio P2, Zustand 09): Fehler und Hinweise getrennt, «Element
// anzeigen» wählt das betroffene Element, «aktualisiert vor …». «PDF herunterladen» steht seit D5
// (1.15) als Hauptaktion in der Werkzeugleiste (designer.tsx).
// Studio P3: meldet Seitenzahl und die am meisten sichtbare Seite («Seite 1 von N» in der Zoomleiste).

import { ReactNode, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { loadSource } from "@/components/documents/designer/component-params";
import { useDesigner } from "@/components/documents/designer/designer-context";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatusBanner } from "@/components/ui/status-banner";
import { ApiError } from "@/lib/api/client";
import { apiErrorMessage, Diagnostic, DocumentRequest, NodeBox, previewDocument, SourceOption } from "@/lib/documents/api";
import { Select } from "@/components/ui/select";

const DEBOUNCE_MS = 700;
// Modus «Einfach»: die Vorschau ist die Arbeitsfläche, Änderungen sollen schneller sichtbar sein
const SIMPLE_DEBOUNCE_MS = 350;
// «aktualisiert vor …» so oft neu berechnen
const AGE_TICK_MS = 5000;

/** Modus «Einfach»: ein Klick in die Vorschau wählt den Knoten bzw. Baustein («source:…»). */
export type PreviewPicking = {
  selected: string | null;
  onPick: (nodeId: string) => void;
  labelFor: (nodeId: string) => string | null;
  // Kontextleiste am gewählten Element (Designer D2): an seinem ersten Rechteck
  bar?: ReactNode;
};

/** Sichtbare Seite (1-basiert) und Seitenzahl des Dokuments. */
export type PageInfo = { page: number; count: number };

type Props = { brandId: string | null; onDiagnostics: (items: Diagnostic[]) => void; picking?: PreviewPicking; onPageInfo?: (info: PageInfo | null) => void };

type PreviewState = { pages: string[]; count: number; diagnostics: Diagnostic[]; boxes: NodeBox[]; pageSize: [number, number] | null };

export function PreviewPanel({ brandId, onDiagnostics, picking, onPageInfo }: Props) {
  const t = useTranslations("documentStudio");
  const { content, documentType, catalog, select, dataMode, setDataMode, protocolId, setProtocolId, sessionTemplateId } = useDesigner();
  const [protocols, setProtocols] = useState<SourceOption[]>([]);
  const [pages, setPages] = useState<string[]>([]);
  const [pageCount, setPageCount] = useState(0);
  const [state, setState] = useState<"idle" | "loading" | "error">("idle");
  const [error, setError] = useState<{ message: string; nodeId?: string | null } | null>(null);
  const [zoom, setZoom] = useState(1);
  const [diagnostics, setDiagnostics] = useState<Diagnostic[]>([]);
  const [boxes, setBoxes] = useState<NodeBox[]>([]);
  const [pageSize, setPageSize] = useState<[number, number] | null>(null);
  const [updatedAt, setUpdatedAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const cache = useRef(new Map<string, PreviewState>());
  const pagesRef = useRef<HTMLDivElement>(null);
  const [visiblePage, setVisiblePage] = useState(1);
  const withBoxes = picking !== undefined;
  const hiddenPages = Math.max(0, pageCount - pages.length);
  // Im Vorlagen-Editor wählt das Backend ohne Auswahl die letzte Sitzung der Vorlage
  const needsProtocol = !sessionTemplateId && (catalog.document_types.find((item) => item.key === documentType)?.needs_protocol ?? false);

  useEffect(() => {
    if (dataMode === "data" && protocols.length === 0) void loadSource("protocols").then(setProtocols);
  }, [dataMode, protocols.length]);

  const key = JSON.stringify([content, dataMode, protocolId, brandId, documentType, sessionTemplateId, withBoxes]);
  const request = (): DocumentRequest => ({ document_type: documentType, content, data_mode: dataMode, protocol_id: dataMode === "data" ? protocolId : null, brand_id: brandId, protocol_template_id: sessionTemplateId });
  useEffect(() => {
    if (updatedAt === null) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), AGE_TICK_MS);
    return () => window.clearInterval(timer);
  }, [updatedAt]);
  const show = (result: PreviewState) => {
    setUpdatedAt(Date.now());
    setPages(result.pages);
    setPageCount(result.count);
    setDiagnostics(result.diagnostics);
    setBoxes(result.boxes);
    setPageSize(result.pageSize);
    onDiagnostics(result.diagnostics);
  };
  useEffect(() => {
    if (dataMode === "data" && needsProtocol && !protocolId) {
      setPages([]);
      return;
    }
    const cached = cache.current.get(key);
    if (cached) {
      show(cached);
      setState("idle");
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setState("loading");
      previewDocument(request(), 12, controller.signal, { nodeBoxes: withBoxes })
        .then((result) => {
          const loaded: PreviewState = { pages: result.pages, count: result.page_count, diagnostics: result.diagnostics, boxes: result.node_boxes ?? [], pageSize: result.page_size ?? null };
          cache.current.set(key, loaded);
          if (cache.current.size > 30) cache.current.delete(cache.current.keys().next().value as string);
          show(loaded);
          setError(null);
          setState("idle");
        })
        .catch((reason) => {
          if (controller.signal.aborted) return;
          const detail = reason instanceof ApiError && reason.detail && typeof reason.detail === "object" ? (reason.detail as { node_id?: string | null }) : null;
          setError({ message: apiErrorMessage(reason, t("preview.failed")), nodeId: detail?.node_id ?? null });
          setState("error");
        });
    }, withBoxes ? SIMPLE_DEBOUNCE_MS : DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
    // onDiagnostics ist stabil genug; die Vorschau hängt nur am Inhalt
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  // Am meisten sichtbare Seite (IntersectionObserver; ohne ihn, z. B. in Tests, bleibt es Seite 1)
  useEffect(() => {
    const container = pagesRef.current;
    if (!container || typeof IntersectionObserver === "undefined" || pages.length === 0) return;
    const ratios = new Map<Element, number>();
    const items = Array.from(container.querySelectorAll(".studio-preview-page"));
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) ratios.set(entry.target, entry.intersectionRatio);
        let best = 0;
        let bestRatio = 0;
        items.forEach((item, index) => {
          const ratio = ratios.get(item) ?? 0;
          if (ratio > bestRatio) {
            best = index;
            bestRatio = ratio;
          }
        });
        if (bestRatio > 0) setVisiblePage(best + 1);
      },
      { threshold: [0, 0.25, 0.5, 0.75, 1] }
    );
    items.forEach((item) => observer.observe(item));
    return () => observer.disconnect();
  }, [pages]);
  useEffect(() => {
    onPageInfo?.(pageCount ? { page: Math.min(visiblePage, pageCount), count: pageCount } : null);
    // onPageInfo ist ein State-Setter des Designers
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visiblePage, pageCount]);
  useEffect(() => () => onPageInfo?.(null), []); // eslint-disable-line react-hooks/exhaustive-deps

  const blockedByProtocol = dataMode === "data" && needsProtocol && !protocolId;
  const age = updatedAt === null ? null : Math.max(0, Math.round((now - updatedAt) / 1000));

  return (
    <section className="studio-preview" aria-label={t("preview.title")}>
      <div className="studio-preview-bar">
        <div className="studio-preview-controls">
          <Select value={dataMode} onChange={(event) => setDataMode(event.target.value as "sample" | "data")} aria-label={t("preview.dataMode")}>
            <option value="sample">{t("preview.sample")}</option>
            <option value="data">{t("preview.realData")}</option>
          </Select>
          {dataMode === "data" && (
            <SearchableSelect options={protocols} getId={(item) => item.id} getLabel={(item) => (item.detail ? `${item.label} · ${item.detail}` : item.label)} value={protocolId} onChange={(item) => setProtocolId(item?.id ?? null)} placeholder={t("preview.chooseProtocol")} nullLabel={sessionTemplateId ? t("preview.latestSession") : t("preview.noProtocol")} />
          )}
          <span className="studio-zoom num">
            <button type="button" className="button-icon-soft button-icon-soft-sm" aria-label={t("toolbar.zoomOut")} onClick={() => setZoom((value) => Math.max(0.5, value - 0.25))}>
              −
            </button>
            <span>{Math.round(zoom * 100)}%</span>
            <button type="button" className="button-icon-soft button-icon-soft-sm" aria-label={t("toolbar.zoomIn")} onClick={() => setZoom((value) => Math.min(2, value + 0.25))}>
              +
            </button>
          </span>
        </div>
        <span className="muted" aria-live="polite">
          {state === "loading" ? t("preview.loading") : pageCount ? t("preview.pages", { count: pageCount }) : ""}
        </span>
      </div>
      {error && (
        <div className="studio-preview-error">
          <StatusBanner tone="error" message={error.message} />
          {error.nodeId && (
            <button type="button" className="button-secondary" onClick={() => select(error.nodeId ?? null)}>
              {t("preview.showElement")}
            </button>
          )}
        </div>
      )}
      <section className="u-grid u-gap-2" aria-label={t("dialogs.issues.title")}>
        <div className="u-flex u-between u-wrap u-gap-2 field-help">
          <span>{t("dialogs.issues.draftNote")}</span>
          {age !== null ? <span className="num">{age < 60 ? t("dialogs.issues.updatedSeconds", { count: age }) : t("dialogs.issues.updatedMinutes", { count: Math.floor(age / 60) })}</span> : null}
        </div>
        {(["error", "warning"] as const).map((severity) => {
          const items = diagnostics.filter((item) => item.severity === severity);
          if (!items.length) return null;
          return (
            <div key={severity} className="u-grid u-gap-1">
              <h3 className="field-label u-m0">{t(severity === "error" ? "dialogs.issues.errors" : "dialogs.issues.warnings", { count: items.length })}</h3>
              <ul className="studio-diagnostics">
                {items.map((item, index) => {
                  const label = `${t(`diagnosticCode.${item.code}`)}${item.detail ? ` · ${item.detail}` : ""}`; // i18n-ok: Trenner zwischen übersetztem Text und Detail
                  return (
                    <li key={index}>
                      {item.node_id ? (
                        <button type="button" className={`${severity === "error" ? "studio-diagnostic studio-diagnostic-error" : "studio-diagnostic"} u-flex u-between u-gap-2`} onClick={() => select(item.node_id)}>
                          <span>{label}</span>
                          <span>{t("preview.showElement")}</span>
                        </button>
                      ) : (
                        <p className="field-help u-m0">{label}</p>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          );
        })}
        {state !== "error" && updatedAt !== null && diagnostics.length === 0 ? <p className="field-help u-m0">{t("dialogs.issues.none")}</p> : null}
      </section>
      {blockedByProtocol && <p className="field-help">{t("preview.protocolRequired")}</p>}
      <div ref={pagesRef} className={picking ? "studio-preview-pages studio-preview-pages-spread" : "studio-preview-pages"} style={{ zoom }}>
        {pages.map((page, index) =>
          picking ? (
            <PickablePage key={index} src={page} alt={t("preview.pageAlt", { page: index + 1 })} boxes={boxes.filter((box) => box.page === index + 1)} pageSize={pageSize} picking={picking} zoom={zoom} barBox={picking.bar ? boxes.find((box) => box.node_id === picking.selected && box.page === index + 1 && !boxes.some((other) => other.node_id === box.node_id && other.page < box.page)) : undefined} />
          ) : (
            // eslint-disable-next-line @next/next/no-img-element
            <img key={index} className="studio-preview-page" src={page} alt={t("preview.pageAlt", { page: index + 1 })} />
          )
        )}
      </div>
      {hiddenPages ? <p className="field-help">{t("preview.morePages", { count: hiddenPages })}</p> : null}
      {picking && pages.length ? <p className="studio-ctx-hint">{t("contextBar.hint")}</p> : null}
    </section>
  );
}

/** Seite mit Klickflächen: je Knoten bzw. Baustein ein Rechteck (Prozent der Seite), grössere
 * zuerst, damit Bausteine innerhalb des Protokollinhalts obenauf liegen. */
function PickablePage({ src, alt, boxes, pageSize, picking, zoom, barBox }: { src: string; alt: string; boxes: NodeBox[]; pageSize: [number, number] | null; picking: PreviewPicking; zoom: number; barBox?: NodeBox }) {
  const ordered = [...boxes].sort((left, right) => right.width * right.height - left.width * left.height);
  const pct = (value: number, axis: 0 | 1) => (pageSize ? `${(value / pageSize[axis]) * 100}%` : "0");
  // Leiste über dem Element, nahe am oberen Rand darunter; schmale Elemente am Rand bündig
  const barPlace = barBox && pageSize ? { below: barBox.y / pageSize[1] < 0.12, edge: (barBox.x + barBox.width / 2) / pageSize[0] < 0.3 ? "start" : (barBox.x + barBox.width / 2) / pageSize[0] > 0.7 ? "end" : "" } : null;
  return (
    <div className="studio-preview-page-wrap">
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img className="studio-preview-page" src={src} alt={alt} />
      {pageSize &&
        ordered.map((box, index) => {
          const label = picking.labelFor(box.node_id);
          if (!label) return null;
          const selected = picking.selected === box.node_id;
          return (
            <button
              key={`${box.node_id}-${index}`}
              type="button"
              className={selected ? "studio-preview-hit studio-preview-hit-selected" : "studio-preview-hit"}
              // Laufzeitposition aus der Vorschau
              style={{ left: `${(box.x / pageSize[0]) * 100}%`, top: `${(box.y / pageSize[1]) * 100}%`, width: `${(box.width / pageSize[0]) * 100}%`, height: `${(box.height / pageSize[1]) * 100}%` }}
              aria-label={label}
              aria-pressed={selected}
              title={label}
              data-hit={box.node_id}
              onClick={() => picking.onPick(box.node_id)}
            >
              {selected && !picking.bar ? <span className="studio-preview-hit-label">{label}</span> : null}
            </button>
          );
        })}
      {barBox && barPlace ? (
        <div
          className={`studio-ctx-anchor${barPlace.below ? " studio-ctx-anchor-below" : ""}${barPlace.edge ? ` studio-ctx-anchor-${barPlace.edge}` : ""}`}
          // Laufzeitposition am Element
          style={{
            top: pct(barPlace.below ? barBox.y + barBox.height : barBox.y, 1),
            left: barPlace.edge === "end" ? undefined : pct(barPlace.edge === "start" ? barBox.x : barBox.x + barBox.width / 2, 0),
            right: barPlace.edge === "end" ? pct((pageSize?.[0] ?? 0) - barBox.x - barBox.width, 0) : undefined,
          }}
        >
          {/* Laufzeitwert: Gegenzoom zur Vorschau */}
          <div style={{ zoom: 1 / zoom }}>{picking.bar}</div>
        </div>
      ) : null}
    </div>
  );
}
