"use client";

// Visual Designer des Document Studio. Links Bibliothek/Struktur/Daten, Mitte Arbeitsfläche
// (angenähert) und/oder Typst-Vorschau (verbindlich), rechts Eigenschaften. Beide Leisten lassen
// sich auf eine Symbolschiene einklappen (beide eingeklappt = «Fokus», studio-panels.ts); die
// App-Navigation ist im Studio immer eine Schiene (ausklappen nur als Überlagerung). Speichern per
// Autosave in den Entwurf (optimistische Sperre gegen parallele Bearbeitung), Undo/Redo,
// Tastaturbedienung und Drag-and-drop. Veröffentlichen prüft die Vorlage serverseitig.
// Studio P2: Menü ⋯ als Zentrale (Modus, Revisionen, Zuweisungen, Bilder und Schriften, Duplizieren,
// Tastenkürzel, Hilfe, Entwurf verwerfen), Dialog «Veröffentlichen» statt Rückfrage und Popover
// «Veröffentlichen blockiert». Dialoge werden erst beim Öffnen geladen (Budget der Studio-Route).
// Studio P3: Speicherkonflikt als Dialog mit wer/wann (409-Detail), Status «Konflikt · nicht
// gespeichert», «in keiner Vorlage verwendet» in der Statuszeile, «Seite 1 von N» in der Zoomleiste.
// Designer D5 (1.15): Ebenen Einfach/Erweitert in der Werkzeugleiste, «So übernehmen» statt
// «Veröffentlichen», Hauptaktion «PDF herunterladen» (downloadPdf: ohne offene Änderungen mit echten
// Daten der normale Export, sonst die Vorschau als PDF mit Aufdruck «Entwurf» bzw. Beispieldaten).

import { useShortcut } from "@/lib/keyboard/use-shortcut";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { DndContext, DragEndEvent, KeyboardSensor, PointerSensor, useSensor, useSensors } from "@dnd-kit/core";
import { useLocale, useTranslations } from "next-intl";
import type { Route } from "next";
import { useRouter } from "next/navigation";

import { BlockAppearancePanel } from "@/components/documents/designer/block-appearance-panel";
import { brandView, mm } from "@/components/documents/designer/brand-preview";
import { Canvas, parseDropId } from "@/components/documents/designer/canvas";
import { useCanvasData } from "@/components/documents/designer/canvas-data";
import { conflictWho } from "@/components/documents/designer/conflict-text";
import { DesignUsageBanner, DetachAction } from "@/components/documents/designer/design-usage-banner";
import { DesignerProvider, DesignerState, SelectedBlock } from "@/components/documents/designer/designer-context";
import { DocumentPanel } from "@/components/documents/designer/document-panel";
import { InsertSource, LeftPanel, nodeLabel } from "@/components/documents/designer/left-panel";
import { PageInfo, PreviewPanel } from "@/components/documents/designer/preview-panel";
import { ElementActions, PropertiesPanel } from "@/components/documents/designer/properties-panel";
import { AutoVerifyOptions } from "@/components/documents/designer/verify-options";
import { areaLabel, DocumentSection, elementPath, RightPanel } from "@/components/documents/designer/right-panel";
import { SimpleDesigner } from "@/components/documents/designer/simple-designer";
import { SaveState, Toolbar, ViewMode } from "@/components/documents/designer/toolbar";
import { ZoomBar, ZOOM_MAX, ZOOM_MIN } from "@/components/documents/designer/zoom-bar";
import { templateDisplayName } from "@/components/documents/studio-labels";
import type { ActionMenuItem } from "@/components/ui/action-menu";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiBaseUrl } from "@/lib/api/client";
import { apiErrorMessage, Brand, Capabilities, ConflictDetail, Diagnostic, DocumentAsset, DocumentTemplateDetail, DocumentTemplateInfo, EditorMode, ProtocolStructure, previewPdf, renderDocument, ReusableComponent, saveBlob, studioApi, StudioCatalog } from "@/lib/documents/api";
import { docsUrl } from "@/lib/docs";
import { useHistory } from "@/lib/documents/history";
import { useStudioPanels } from "@/lib/documents/studio-panels";
import { useForceNavRail } from "@/lib/hooks/use-app-nav";
import { Area, AUTO_VERIFY_ID, autoVerifyActive, BrandTokens, duplicateNode, insertNode, locate, moveNode, moveWithinParent, pageDimensions, removeNode, TemplateContent, TemplateNode, withFreshIds } from "@/lib/documents/layout";

// Dialoge erst beim Öffnen laden
const PublishDialog = dynamic(() => import("@/components/documents/designer/publish-dialogs").then((m) => m.PublishDialog), { ssr: false });
const PublishBlockedPopover = dynamic(() => import("@/components/documents/designer/publish-dialogs").then((m) => m.PublishBlockedPopover), { ssr: false });
const RevisionsModal = dynamic(() => import("@/components/documents/revisions-modal").then((m) => m.RevisionsModal), { ssr: false });
const AssignmentsModal = dynamic(() => import("@/components/documents/assignments-modal").then((m) => m.AssignmentsModal), { ssr: false });
const ConflictDialog = dynamic(() => import("@/components/documents/designer/conflict-dialog").then((m) => m.ConflictDialog), { ssr: false });
const ShortcutHelp = dynamic(() => import("@/components/ui/shortcut-help").then((m) => m.ShortcutHelp), { ssr: false });

type StudioDialog = { kind: "publish" } | { kind: "revisions" } | { kind: "assignments"; templates: DocumentTemplateInfo[] } | { kind: "shortcuts" };

const AUTOSAVE_MS = 1200;
// Platz links (Bereichsbeschriftungen) und rechts neben der Seite auf der Arbeitsfläche, in px
const CANVAS_GUTTER_PX = 84 + 32;
// Ab dieser Breite der Mitte startet der Designer geteilt (Arbeitsfläche + Vorschau)
const SPLIT_MIN_CENTER_PX = 900;
const SPLIT_CANVAS_SHARE = 3 / 5;
const MODE_STORAGE_KEY = "hocx.documentStudio.mode";

type Loaded = { template: DocumentTemplateDetail; catalog: StudioCatalog; capabilities: Capabilities; brands: Brand[]; assets: DocumentAsset[]; components: ReusableComponent[] };

/** ``sessionTemplateId``: eingebettet im Vorlagen-Editor einer Sitzungsvorlage; die Vorschau zeigt
 * deren Traktanden mit den Inhalten der letzten Sitzung. ``onDetach``: Weg «nur für diese Vorlage
 * ändern» im Hinweis, wenn die Gestaltung auch anderswo verwendet wird. */
export function TemplateDesigner({ templateId, sessionTemplateId = null, onDetach = null }: { templateId: string; sessionTemplateId?: string | null; onDetach?: DetachAction | null }) {
  const t = useTranslations("documentStudio");
  // Eigenständiges Studio (nicht eingebettet im Vorlagen-Editor): App-Navigation als Schiene. Vor dem
  // Laden der Daten, damit die Schiene schon mit der Hydrierung steht (vorher: Inline-Skript im Root-Layout).
  useForceNavRail(!sessionTemplateId);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    Promise.all([studioApi.getTemplate(templateId), studioApi.catalog(), studioApi.capabilities(), studioApi.brands(), studioApi.assets(), studioApi.components()])
      .then(([template, catalog, capabilities, brands, assets, components]) => setLoaded({ template, catalog, capabilities, brands: brands ?? [], assets: assets ?? [], components: components ?? [] }))
      .catch((reason) => setError(apiErrorMessage(reason, t("designer.loadFailed"))));
    // t/toast sind während der Lebensdauer der Komponente unveränderlich
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [templateId]);
  if (error) return <StatusBanner tone="error" message={error} />;
  if (!loaded) return <p className="muted">{t("common.loading")}</p>;
  return <DesignerWorkspace key={loaded.template.working_revision_id ?? loaded.template.id} initial={loaded} sessionTemplateId={sessionTemplateId} onDetach={onDetach} />;
}

/** Gemerkter Modus; wer kein Corporate Design verwaltet (keine Admin-Rechte), startet immer im
 * Modus «Einfach» und kann von dort aus «Erweitert» öffnen. */
function readMode(capabilities: Capabilities): EditorMode {
  if (!capabilities.manage_brand) return "simple";
  try {
    const value = window.localStorage.getItem(MODE_STORAGE_KEY);
    // Früherer Modus «Experte» ist in «Erweitert» aufgegangen
    return value === "advanced" || value === "expert" ? "advanced" : "simple";
  } catch {
    return "simple";
  }
}

function DesignerWorkspace({ initial, sessionTemplateId, onDetach }: { initial: Loaded; sessionTemplateId: string | null; onDetach: DetachAction | null }) {
  const t = useTranslations("documentStudio");
  const tPdf = useTranslations("documentPdf");
  const router = useRouter();
  const toast = useToast();
  const confirm = useConfirm();
  const [template, setTemplate] = useState(initial.template);
  const history = useHistory<TemplateContent>(initial.template.content);
  const content = history.value;
  const [selectedId, setSelectedIdState] = useState<string | null>(null);
  const [selectedBlock, setSelectedBlock] = useState<SelectedBlock | null>(null);
  const [protocolStructure, setProtocolStructure] = useState<ProtocolStructure | null>(null);
  // Knoten und Baustein schliessen sich aus: rechts steht immer genau eine Auswahl
  const setSelectedId = useCallback((id: string | null) => {
    setSelectedBlock(null);
    setSelectedIdState(id);
  }, []);
  const selectBlock = useCallback((block: SelectedBlock | null) => {
    setSelectedIdState(null);
    setSelectedBlock(block);
  }, []);
  const [mode, setModeState] = useState<EditorMode>("simple");
  const [view, setView] = useState<ViewMode>("split");
  const [zoom, setZoom] = useState(0.8);
  const centerRef = useRef<HTMLElement>(null);
  const panels = useStudioPanels();
  const [focusSection, setFocusSection] = useState<{ section: DocumentSection; at: number } | null>(null);
  const [activeArea, setActiveArea] = useState<Area>("body");
  const [assets, setAssets] = useState(initial.assets);
  const [components, setComponents] = useState(initial.components);
  const [saveDiagnostics, setSaveDiagnostics] = useState<Diagnostic[]>(initial.template.diagnostics);
  const [previewDiagnostics, setPreviewDiagnostics] = useState<Diagnostic[]>([]);
  // Im Vorlagen-Editor gleich mit echten Daten (Traktanden der Vorlage, Inhalte der letzten Sitzung)
  const [dataMode, setDataMode] = useState<"sample" | "data">(sessionTemplateId ? "data" : "sample");
  const [protocolId, setProtocolId] = useState<string | null>(null);
  const [saveState, setSaveState] = useState<SaveState>("saved");
  // 409: wer/wann (nur soweit das Backend es nennt); der Dialog lässt sich schliessen, die Leiste bleibt
  const [conflict, setConflict] = useState<ConflictDetail | null>(null);
  const [conflictOpen, setConflictOpen] = useState(false);
  const [pageInfo, setPageInfo] = useState<PageInfo | null>(null);
  const locale = useLocale();
  const initialBrandMode = (initial.template.draft_revision ?? initial.template.published_revision)?.brand_mode ?? "follow";
  const [brandMode, setBrandMode] = useState<"follow" | "pinned">(initialBrandMode);
  const [name, setName] = useState(templateDisplayName(t, initial.template));
  const [dialog, setDialog] = useState<StudioDialog | null>(null);
  const [blockedOpen, setBlockedOpen] = useState(false);
  const [pdfBusy, setPdfBusy] = useState(false);
  // Speicherstand in Refs: Autosave-Timer und laufende Anfragen lesen immer den aktuellen
  // Stand statt der Closure des Renders, in dem sie gestartet wurden (sonst veraltete
  // Sperrversion -> Schein-Konflikt, bzw. «gespeichert» trotz neuerer Änderungen).
  const lockRef = useRef<number | null>(initial.template.draft_revision?.lock_version ?? null);
  const savedContent = useRef<TemplateContent>(initial.template.content);
  const savedBrandMode = useRef<"follow" | "pinned">(initialBrandMode);
  const contentRef = useRef<TemplateContent>(content);
  const brandModeRef = useRef(brandMode);
  contentRef.current = content;
  brandModeRef.current = brandMode;
  // Laufender Speichervorgang; weitere Aufrufe währenddessen werden danach nachgeholt
  const inFlight = useRef<Promise<void> | null>(null);
  const saveAgain = useRef(false);
  const isDirty = () => contentRef.current !== savedContent.current || brandModeRef.current !== savedBrandMode.current;
  const editable = template.editable;

  useEffect(() => setModeState(readMode(initial.capabilities)), [initial.capabilities]);
  // Bausteine der Sitzungsvorlage für die Darstellung je Baustein (nur bei eigener Gestaltung)
  useEffect(() => {
    studioApi
      .protocolStructure(initial.template.id)
      .then((loaded) => setProtocolStructure(loaded ?? null))
      .catch(() => setProtocolStructure({ owned: false, session_template_name: null, elements: [] }));
  }, [initial.template.id]);
  const setMode = (next: EditorMode) => {
    setModeState(next);
    try {
      window.localStorage.setItem(MODE_STORAGE_KEY, next);
    } catch {
      // Speicher nicht verfügbar: Modus gilt nur für diese Sitzung
    }
  };

  const brand = useMemo(() => {
    const selected = initial.brands.find((item) => item.id === template.brand_id) ?? initial.brands.find((item) => item.is_default) ?? initial.brands[0];
    return brandView((selected?.tokens ?? null) as BrandTokens, content.settings.brand_overrides);
  }, [initial.brands, template.brand_id, content.settings.brand_overrides]);

  // Zoom an die verfügbare Breite anpassen (beim Öffnen und bei Ansicht/Seitenformat-Wechsel)
  const master = content.masters.find((item) => item.id === content.settings.default_master) ?? content.masters[0];
  const [pageWidthMm] = pageDimensions(content.page, master?.orientation);
  useLayoutEffect(() => {
    const width = centerRef.current?.clientWidth ?? 0;
    if (width && width < SPLIT_MIN_CENTER_PX) setView((current) => (current === "split" ? "design" : current));
  }, []);
  const fitZoom = useCallback(
    (limit = 1.2) => {
      const width = centerRef.current?.clientWidth ?? 0;
      if (!width || view === "preview") return;
      const available = width * (view === "split" ? SPLIT_CANVAS_SHARE : 1) - CANVAS_GUTTER_PX;
      const fitted = Math.round((available / mm(pageWidthMm, 1)) * 20) / 20;
      setZoom(Math.min(limit, Math.max(ZOOM_MIN, fitted)));
    },
    [view, pageWidthMm]
  );
  // Beim Öffnen und bei Ansicht/Seitenformat/Leisten-Wechsel anpassen (höchstens 120 %)
  useLayoutEffect(() => fitZoom(), [fitZoom, panels.left, panels.right, mode]);

  // ── Speichern ───────────────────────────────────────────────────────────
  const runSave = useCallback(
    async (force: boolean) => {
      let overwrite = force;
      do {
        saveAgain.current = false;
        const snapshot = contentRef.current;
        const snapshotMode = brandModeRef.current;
        setSaveState("saving");
        try {
          const result = await studioApi.saveDraft(template.id, { content: snapshot, lock_version: overwrite ? null : lockRef.current, brand_mode: snapshotMode });
          overwrite = false;
          savedContent.current = snapshot;
          savedBrandMode.current = snapshotMode;
          lockRef.current = result.revision.lock_version;
          setSaveDiagnostics(result.diagnostics);
          setTemplate((current) => ({ ...current, draft_revision: result.revision }));
          setConflict(null);
          setConflictOpen(false);
          setSaveState(isDirty() ? "dirty" : "saved");
        } catch (reason) {
          saveAgain.current = false;
          if (reason instanceof ApiError && reason.status === 409) {
            setConflict(reason.detail && typeof reason.detail === "object" ? (reason.detail as ConflictDetail) : {});
            setConflictOpen(true);
            setSaveState("conflict");
            return;
          }
          const detail = reason instanceof ApiError && reason.detail && typeof reason.detail === "object" ? (reason.detail as { node_id?: string; code?: string }) : null;
          if (detail?.node_id) setSelectedId(detail.node_id);
          setSaveState("error");
          toast(apiErrorMessage(reason, t("designer.saveFailed")), "error");
          return;
        }
        // Während der Anfrage angeforderte Speicherung (Timer/Strg+S) jetzt nachholen
      } while (saveAgain.current && isDirty());
    },
    // isDirty liest nur Refs
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [template.id, toast, t]
  );

  const save = useCallback(
    (force = false): Promise<void> => {
      if (!editable) return Promise.resolve();
      if (inFlight.current) {
        // Nie zwei Anfragen parallel: die zweite käme mit veralteter Sperrversion an
        saveAgain.current = true;
        return inFlight.current;
      }
      const running = runSave(force).finally(() => {
        inFlight.current = null;
      });
      inFlight.current = running;
      return running;
    },
    [editable, runSave]
  );

  useEffect(() => {
    if (!editable || !isDirty() || saveState === "conflict") return;
    if (!inFlight.current) setSaveState("dirty");
    const timer = window.setTimeout(() => void save(), AUTOSAVE_MS);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [content, brandMode]);

  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (saveState === "dirty" || saveState === "saving" || saveState === "conflict") {
        event.preventDefault();
        event.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [saveState]);

  // Verlassen mit ungespeicherten Änderungen (STUDIO-016): beforeunload deckt nur Neuladen und
  // Schliessen ab, nicht die client-seitige Navigation der App. Interne Links und «Zurück» speichern
  // zuerst; gelingt das nicht, fragt der Designer nach.
  const leave = useCallback(
    async (href: string) => {
      if (editable && (inFlight.current || isDirty())) {
        await save();
        if (isDirty() && !(await confirm({ message: t("designer.leaveUnsaved"), tone: "danger", confirmLabel: t("designer.leaveAnyway") }))) return;
      }
      router.push(href as Route);
    },
    // isDirty liest nur Refs
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [editable, save, confirm, router, t]
  );

  useEffect(() => {
    const onClick = (event: MouseEvent) => {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const anchor = (event.target as Element | null)?.closest?.("a[href]") as HTMLAnchorElement | null;
      if (!anchor || anchor.target === "_blank" || anchor.hasAttribute("download")) return;
      const url = new URL(anchor.href, window.location.href);
      if (url.origin !== window.location.origin || (url.pathname === window.location.pathname && url.search === window.location.search)) return;
      if (!editable || (!inFlight.current && !isDirty())) return;
      event.preventDefault();
      event.stopPropagation();
      void leave(url.pathname + url.search + url.hash);
    };
    document.addEventListener("click", onClick, true);
    return () => document.removeEventListener("click", onClick, true);
    // isDirty liest nur Refs
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editable, leave]);

  async function rename(next: string) {
    setName(next);
    if (!next.trim()) return;
    try {
      await studioApi.updateTemplate(template.id, { name: next.trim() });
    } catch (reason) {
      toast(apiErrorMessage(reason, t("designer.saveFailed")), "error");
    }
  }

  async function changeBrand(brandId: string | null) {
    try {
      const updated = brandId ? await studioApi.updateTemplate(template.id, { brand_id: brandId }) : await studioApi.updateTemplate(template.id, { clear_brand: true });
      setTemplate((current) => ({ ...current, brand_id: updated.brand_id }));
    } catch (reason) {
      toast(apiErrorMessage(reason, t("designer.saveFailed")), "error");
    }
  }

  /** «Veröffentlichen»: erst speichern, mit Fehlern das Popover «blockiert», sonst der Dialog. */
  async function requestPublish() {
    // Veröffentlicht wird der serverseitige Entwurf: vorher alle Änderungen speichern
    if (inFlight.current || isDirty()) await save();
    if (isDirty()) return;
    if (saveDiagnostics.some((item) => item.severity === "error")) {
      setBlockedOpen(true);
      return;
    }
    setDialog({ kind: "publish" });
  }

  async function confirmPublish(note: string | null) {
    try {
      const published = await studioApi.publish(template.id, note);
      setTemplate(published);
      lockRef.current = null;
      setDialog(null);
      toast(t("designer.published"), "success");
    } catch (reason) {
      const detail = reason instanceof ApiError && reason.detail && typeof reason.detail === "object" ? (reason.detail as { diagnostics?: Diagnostic[] }) : null;
      if (detail?.diagnostics) {
        setSaveDiagnostics(detail.diagnostics);
        setDialog(null);
        if (detail.diagnostics.some((item) => item.severity === "error")) setBlockedOpen(true);
      }
      toast(apiErrorMessage(reason, t("designer.publishFailed")), "error");
    }
  }

  function resetBrandMode(reloaded: DocumentTemplateDetail) {
    const next = (reloaded.draft_revision ?? reloaded.published_revision)?.brand_mode ?? "follow";
    savedBrandMode.current = next;
    brandModeRef.current = next;
    setBrandMode(next);
  }

  async function discard() {
    if (!(await confirm({ message: t("designer.discardConfirm"), tone: "danger", confirmLabel: t("toolbar.discard") }))) return;
    try {
      const reloaded = await studioApi.discardDraft(template.id);
      setTemplate(reloaded);
      history.reset(reloaded.content);
      savedContent.current = reloaded.content;
      resetBrandMode(reloaded);
      lockRef.current = null;
      setSaveState("saved");
    } catch (reason) {
      toast(apiErrorMessage(reason, t("common.actionFailed")), "error");
    }
  }

  /** Stand vom Server neu laden (Konflikt, wiederhergestellte Revision). */
  async function reloadFromServer() {
    const reloaded = await studioApi.getTemplate(template.id);
    setTemplate(reloaded);
    history.reset(reloaded.content);
    savedContent.current = reloaded.content;
    resetBrandMode(reloaded);
    lockRef.current = reloaded.draft_revision?.lock_version ?? null;
    setConflict(null);
    setConflictOpen(false);
    setSaveState("saved");
  }

  async function duplicateSystem() {
    try {
      if (editable && (inFlight.current || isDirty())) await save();
      const copy = await studioApi.duplicateTemplate(template.id, t("library.copyName", { name }));
      router.push(`/documents/templates/${copy.id}`);
    } catch (reason) {
      toast(apiErrorMessage(reason, t("common.actionFailed")), "error");
    }
  }

  // ── Einfügen und Verschieben ────────────────────────────────────────────
  const buildNode = useCallback(
    (source: InsertSource): TemplateNode | null => {
      if (source.kind === "library") {
        const entry = initial.catalog.library.find((item) => item.key === source.key);
        return entry ? withFreshIds(entry.node as TemplateNode) : null;
      }
      if (source.kind === "component") return withFreshIds({ id: "", type: "component_ref", component_id: source.id });
      const binding = initial.catalog.bindings.find((item) => item.path === source.path);
      if (!binding) return null;
      if (binding.type === "image") return withFreshIds({ id: "", type: "image", source: { kind: "binding", path: binding.path }, style: { width: "40mm" } });
      if (binding.type === "list") {
        return withFreshIds({
          id: "",
          type: "table",
          source: binding.path,
          columns: binding.item_fields.slice(0, 4).map((field) => ({ id: "", header: { default: [{ t: "text", v: t(`bindingField.${field.key}`) }] }, cell: { default: [{ t: "bind", path: `item.${field.key}` }] }, width: "auto", align: "left" })),
        });
      }
      return withFreshIds({ id: "", type: "text", content: { default: [{ t: "bind", path: binding.path, ...(binding.type === "date" ? { format: { date: "long" } } : {}) }] } });
    },
    [initial.catalog, t]
  );

  const insertAtSelection = useCallback(
    (source: InsertSource) => {
      const node = buildNode(source);
      if (!node || !editable) return;
      const location = selectedId ? locate(content, selectedId) : null;
      let next: TemplateContent;
      if (location && initial.catalog.node_types[location.node.type]?.container && location.node.type !== "row") {
        next = insertNode(content, location.area, location.node.id, location.node.children?.length ?? 0, node);
      } else if (location) {
        next = insertNode(content, location.area, location.parentId, location.index + 1, node);
      } else {
        const nodes = activeArea === "body" ? content.body : activeArea === "title_page" ? content.title_page.children : [];
        next = insertNode(content, activeArea, null, nodes.length, node);
      }
      history.set(next);
      setSelectedId(node.id);
    },
    [buildNode, editable, selectedId, content, initial.catalog.node_types, activeArea, history]
  );

  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 4 } }), useSensor(KeyboardSensor));
  const onDragEnd = (event: DragEndEvent) => {
    if (!editable || !event.over) return;
    const target = parseDropId(String(event.over.id));
    if (!target) return;
    const data = event.active.data.current as InsertSource | { kind: "node"; id: string } | undefined;
    if (!data) return;
    if (data.kind === "node") {
      history.set(moveNode(content, data.id, target.area, target.parentId, target.index));
      return;
    }
    const node = buildNode(data);
    if (!node) return;
    history.set(insertNode(content, target.area, target.parentId, target.index, node));
    setSelectedId(node.id);
  };

  // ── Tastatur ────────────────────────────────────────────────────────────
  // Definitionen: lib/keyboard/registry.ts (Gruppe «designer»). Der Dispatcher lässt Kürzel ohne
  // Modifier beim Tippen und in offenen Dialogen (Revisionen, Zuweisungen, Rückfrage) aus; Strg+Z
  // in einem Feld bleibt das Rückgängig des Feldes. Löschen/Duplizieren/Verschieben nur mit Fokus
  // auf Arbeitsfläche oder Struktur, nicht z. B. auf einem Knopf der Werkzeugleiste.
  const onElements = (event: KeyboardEvent) => {
    const target = event.target;
    if (target instanceof HTMLElement && target.closest(".studio-zoombar")) return false;
    return !(target instanceof HTMLElement) || target === document.body || !!target.closest('.studio-center, [role="tree"]');
  };
  useShortcut("designer.save", () => {
    void save();
  });
  useShortcut("designer.undo", () => {
    history.undo();
  });
  useShortcut("designer.redo", () => {
    history.redo();
  });
  useShortcut("designer.delete", (event) => {
    if (!editable || !selectedId || selectedId === AUTO_VERIFY_ID || !onElements(event)) return false;
    history.set(removeNode(content, selectedId));
    setSelectedId(null);
  });
  useShortcut("designer.duplicate", (event) => {
    if (!editable || !selectedId || selectedId === AUTO_VERIFY_ID || !onElements(event)) return false;
    const result = duplicateNode(content, selectedId);
    history.set(result.content);
    if (result.newId) setSelectedId(result.newId);
  });
  useShortcut("designer.move", (event) => {
    if (!editable || !selectedId || selectedId === AUTO_VERIFY_ID || !onElements(event)) return false;
    history.set(moveWithinParent(content, selectedId, event.key === "ArrowUp" ? -1 : 1));
  });
  useShortcut(
    "designer.deselect",
    (event) => {
      if (!editable || !onElements(event)) return false;
      setSelectedId(null);
    },
    { preventDefault: false }
  );

  // Sitzungsdokumente (Protokoll, Einladung …) und alle anderen Vorlagen liegen gemeinsam unter
  // «Dokumentvorlagen» - dorthin führt auch «Zurück».
  const isSessionDocument = initial.catalog.document_types.find((item) => item.key === template.document_type)?.needs_protocol ?? false;
  const canvasData = useCanvasData({
    content,
    documentType: template.document_type,
    dataMode,
    protocolId,
    brandId: template.brand_id,
    needsProtocol: !sessionTemplateId && isSessionDocument,
    sessionTemplateId,
  });

  const diagnostics = useMemo(() => {
    const seen = new Set<string>();
    // Ohne Vorschau (nur Arbeitsfläche) kommen die Hinweise aus der Arbeitsflächen-Antwort
    const canvasDiagnostics = view === "design" ? (canvasData?.diagnostics ?? []) : [];
    return [...saveDiagnostics, ...previewDiagnostics, ...canvasDiagnostics].filter((item) => {
      const key = `${item.node_id}|${item.code}|${item.detail}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  }, [saveDiagnostics, previewDiagnostics, canvasData, view]);

  const state: DesignerState = {
    content,
    setContent: history.set,
    selectedId,
    select: setSelectedId,
    mode,
    catalog: initial.catalog,
    capabilities: initial.capabilities,
    brand,
    brands: initial.brands,
    assets,
    setAssets,
    components,
    setComponents,
    diagnostics,
    documentType: template.document_type,
    editable,
    activeArea,
    setActiveArea,
    dataMode,
    setDataMode,
    protocolId,
    setProtocolId,
    canvasData,
    sessionTemplateId,
    protocolStructure,
    selectedBlock,
    selectBlock,
  };

  const status = template.draft_revision ? "draft" : template.published_revision ? "published" : "unpublished";
  // «In Gebrauch» nur bei echter Verwendung: Standardvorlage oder einer Sitzungsvorlage zugewiesen
  const inUse = !!template.published_revision && (template.is_default || (template.used_in ?? []).length > 0);
  // «PDF herunterladen»: ohne offene Änderungen und mit gewähltem Protokoll der normale Export der
  // aktiven Fassung, sonst die Vorschau als PDF (Beispieldaten frei, echte Daten mit Aufdruck «Entwurf»)
  const pdfBlocked = dataMode === "data" && !sessionTemplateId && isSessionDocument && !protocolId;
  const pdfIsExport = status === "published" && saveState === "saved" && dataMode === "data" && !!protocolId;
  async function downloadPdf() {
    setPdfBusy(true);
    try {
      if (pdfIsExport) {
        const result = await renderDocument({ document_type: template.document_type, template_id: template.id, protocol_id: protocolId, brand_id: template.brand_id, data_mode: "data" });
        if (result.content_url) window.open(`${browserApiBaseUrl}${result.content_url}`, "_blank", "noopener,noreferrer");
        toast(t("dialogs.pdf.exported"), "success");
      } else {
        const { blob, filename } = await previewPdf({ document_type: template.document_type, content, data_mode: dataMode, protocol_id: dataMode === "data" ? protocolId : null, brand_id: template.brand_id, protocol_template_id: sessionTemplateId });
        saveBlob(blob, filename);
      }
    } catch (reason) {
      toast(apiErrorMessage(reason, t("dialogs.pdf.failed")), "error");
    } finally {
      setPdfBusy(false);
    }
  }
  const errorCount = diagnostics.filter((item) => item.severity === "error").length;
  const caps = initial.capabilities;

  async function openRevisions() {
    if (editable && (inFlight.current || isDirty())) await save();
    setDialog({ kind: "revisions" });
  }

  async function openAssignments() {
    try {
      setDialog({ kind: "assignments", templates: (await studioApi.listTemplates()) ?? [] });
    } catch (reason) {
      toast(apiErrorMessage(reason, t("assignments.loadFailed")), "error");
    }
  }

  // Menü ⋯ (Design 45feb388e3e2, Zustand 11): Modus, Verwaltung, Hilfe, zuletzt das Verwerfen
  const helpUrl = docsUrl("dokumente");
  // Der Moduswechsel steht seit D5 (1.15) als Umschalter in der Werkzeugleiste
  const menuItems: ActionMenuItem[] = [];
  const manage: ActionMenuItem[] = [];
  if (editable) manage.push({ label: t("dialogs.menu.revisions"), onClick: () => void openRevisions() });
  if (caps.publish_templates) manage.push({ label: t("dialogs.menu.assignments"), onClick: () => void openAssignments() });
  manage.push({ label: t("dialogs.menu.assets"), onClick: () => void leave("/documents/assets") });
  if (caps.edit_templates) manage.push({ label: t("dialogs.menu.duplicate"), onClick: () => void duplicateSystem() });
  menuItems.push(...manage);
  menuItems.push({ label: t("dialogs.menu.shortcuts"), onClick: () => setDialog({ kind: "shortcuts" }), separatorBefore: menuItems.length > 0 });
  if (helpUrl) menuItems.push({ label: t("dialogs.menu.help"), onClick: () => window.open(helpUrl, "_blank", "noopener,noreferrer") });
  if (editable && template.draft_revision && template.published_revision) menuItems.push({ label: t("toolbar.discard"), onClick: () => void discard(), danger: true, separatorBefore: true });

  const diagnosticLabel = (item: Diagnostic) => `${t(`diagnosticCode.${item.code}`)}${item.detail ? ` · ${item.detail}` : ""}`; // i18n-ok: Trenner zwischen übersetztem Text und Detail

  return (
    <DesignerProvider value={state}>
      <DndContext sensors={sensors} onDragEnd={onDragEnd}>
        <div className="studio-designer">
          <Toolbar
            name={name}
            onRename={(next) => void rename(next)}
            editable={editable}
            saveState={saveState}
            onSave={() => void save()}
            canUndo={history.canUndo}
            canRedo={history.canRedo}
            onUndo={history.undo}
            onRedo={history.redo}
            mode={mode}
            onModeChange={setMode}
            view={view}
            onViewChange={setView}
            status={status}
            inUse={inUse}
            pdf={{
              onDownload: () => void downloadPdf(),
              busy: pdfBusy,
              disabled: pdfBlocked,
              title: pdfIsExport ? t("dialogs.pdf.exportTitle") : dataMode === "data" || sessionTemplateId ? t("dialogs.pdf.dataTitle") : t("dialogs.pdf.sampleTitle"),
            }}
            canPublish={(initial.capabilities.publish_templates || (initial.capabilities.edit_templates && !!template.session_template_id)) && editable}
            onPublish={() => void requestPublish()}
            onBack={sessionTemplateId ? undefined : () => void leave("/documents")}
            errorCount={errorCount}
            usageNote={isSessionDocument && editable ? ((template.used_in ?? []).length ? t("usageStatus.usedIn", { count: (template.used_in ?? []).length }) : t("usageStatus.unused")) : null}
            onShowErrors={() => setBlockedOpen(true)}
            menuItems={menuItems}
            renderPublishPopover={(anchor) =>
              blockedOpen && errorCount > 0 ? (
                <PublishBlockedPopover
                  anchorRef={anchor}
                  onClose={() => setBlockedOpen(false)}
                  diagnostics={diagnostics}
                  labelFor={diagnosticLabel}
                  onShow={(nodeId) => {
                    if (mode === "simple") setMode("advanced");
                    setSelectedId(nodeId);
                    panels.setRight(true);
                  }}
                />
              ) : null
            }
            panels={mode === "simple" ? undefined : { left: panels.left, right: panels.right, onToggleLeft: panels.toggleLeft, onToggleRight: panels.toggleRight }}
          />
          {isSessionDocument && editable && <DesignUsageBanner template={template} embedded={!!sessionTemplateId} onDetach={onDetach} />}
          {!editable && (
            <div className="studio-readonly">
              <StatusBanner tone="info" message={template.origin === "system" ? t("designer.systemReadOnly") : t("designer.readOnly")} />
              {initial.capabilities.edit_templates && (
                <button type="button" className="button-primary" onClick={() => void duplicateSystem()}>
                  {t("library.customize")}
                </button>
              )}
            </div>
          )}
          {saveState === "conflict" && (
            <div className="studio-readonly">
              <StatusBanner tone="error" message={`${t("designer.conflict")} ${conflictWho(t, locale, conflict)}`} />
              <button type="button" className="button-secondary" onClick={() => void reloadFromServer()}>
                {t("designer.conflictReload")}
              </button>
              <button type="button" className="button-danger" onClick={() => void save(true)}>
                {t("designer.conflictOverwrite")}
              </button>
            </div>
          )}
          {mode === "simple" ? (
            <SimpleDesigner brandId={template.brand_id} onDiagnostics={setPreviewDiagnostics} onOpenAdvanced={() => setMode("advanced")} />
          ) : (
          <div className={`studio-workspace studio-workspace-${view}`}>
            <LeftPanel onInsert={insertAtSelection} open={panels.left} onOpenChange={panels.setLeft} />
            <main ref={centerRef} className="studio-center" aria-label={t("designer.workspace")}>
              {view !== "preview" && (
                <div className="studio-canvas-wrap">
                  <Canvas zoom={zoom} />
                  <ZoomBar zoom={zoom} onZoom={setZoom} onFit={() => fitZoom(ZOOM_MAX)} pages={view === "split" ? pageInfo : null} />
                </div>
              )}
              {view !== "design" && <PreviewPanel brandId={template.brand_id} onDiagnostics={setPreviewDiagnostics} onPageInfo={setPageInfo} />}
            </main>
            {(() => {
              const jump = (section: DocumentSection) => {
                setSelectedId(null);
                panels.setRight(true);
                setFocusSection({ section, at: Date.now() });
              };
              const blockNode = selectedBlock ? locate(content, selectedBlock.nodeId) : null;
              const selected = !blockNode && selectedId ? locate(content, selectedId) : null;
              if (blockNode) {
                return (
                  <RightPanel open={panels.right} onOpenChange={panels.setRight} onJump={jump} title={t("blockAppearance.title")}>
                    <BlockAppearancePanel />
                  </RightPanel>
                );
              }
              if (selectedId === AUTO_VERIFY_ID && autoVerifyActive(content)) {
                return (
                  <RightPanel open={panels.right} onOpenChange={panels.setRight} onJump={jump} title={t("autoVerify.title")} subtitle={t("autoVerify.subtitle")}>
                    <fieldset className="studio-prop-fieldset" disabled={!editable}>
                      <div className="studio-prop-group">
                        <div className="studio-prop-body">
                          <p className="field-help">{t("autoVerify.help")}</p>
                          <AutoVerifyOptions />
                        </div>
                      </div>
                    </fieldset>
                  </RightPanel>
                );
              }
              if (selected) {
                return (
                  <RightPanel
                    open={panels.right}
                    onOpenChange={panels.setRight}
                    onJump={jump}
                    title={t(`nodeType.${selected.node.type}`)}
                    subtitle={elementPath(content, selected.node.id, (area) => areaLabel(t, area), (node) => nodeLabel(t, tPdf, node))}
                    footer={<ElementActions />}
                  >
                    <PropertiesPanel />
                  </RightPanel>
                );
              }
              return (
                <RightPanel open={panels.right} onOpenChange={panels.setRight} onJump={jump} title={t("document.title")} subtitle={t("workspace.document.noSelection")}>
                  <DocumentPanel brandId={template.brand_id} brandMode={brandMode} onBrandChange={(id) => void changeBrand(id)} onBrandModeChange={setBrandMode} brandLocked={!!template.published_revision && !initial.capabilities.publish_templates} focusSection={focusSection} />
                </RightPanel>
              );
            })()}
          </div>
          )}
          {dialog?.kind === "publish" && <PublishDialog template={template} onClose={() => setDialog(null)} onConfirm={confirmPublish} />}
          {dialog?.kind === "revisions" && (
            <RevisionsModal
              template={template}
              onClose={() => setDialog(null)}
              onRestored={() => {
                setDialog(null);
                void reloadFromServer();
              }}
            />
          )}
          {dialog?.kind === "assignments" && <AssignmentsModal open onClose={() => setDialog(null)} types={initial.catalog.document_types} templates={dialog.templates} />}
          {dialog?.kind === "shortcuts" && <ShortcutHelp open onClose={() => setDialog(null)} />}
          {saveState === "conflict" && conflictOpen && (
            <ConflictDialog
              detail={conflict}
              onClose={() => setConflictOpen(false)}
              onReload={() => void reloadFromServer()}
              onOverwrite={() => {
                setConflictOpen(false);
                void save(true);
              }}
            />
          )}
        </div>
      </DndContext>
    </DesignerProvider>
  );
}
