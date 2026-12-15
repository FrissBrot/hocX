"use client";

// «Design ändern» im Protokoll (Designer D4, 1.15; 1.17 als L-Dialog mit Vorschau links): Live-Vorschau des echten
// Protokolls, Stil, Hauptfarbe und Abschnitten ein/aus. Wirkt immer auf die Gestaltung der
// Sitzungsvorlage (nie nur auf dieses Protokoll, Entscheid 10.12.2026) und veröffentlicht direkt
// («So übernehmen»); bestehende PDFs bleiben unverändert. Regeln (Rechte, geteilte Gestaltung,
// fremder Entwurf) im Backend: backend/app/documents/session_design.py. Wird erst beim Öffnen
// nachgeladen (protocol-header.tsx), samt eigenem CSS.

import "@/app/styles/protocol-design.css";

import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { StudioIcon } from "@/components/documents/designer/studio-icons";
import { SessionDesignUsage } from "@/components/template/session-design-used-in";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { ApiError } from "@/lib/api/client";
import { apiErrorMessage, previewDocument, ProtocolDesign, QuickChanges, studioApi } from "@/lib/documents/api";
import { templateDisplayName } from "@/components/documents/studio-labels";
import { applyQuickChanges, blockLabel } from "@/lib/documents/simple";

type Props = { protocolId: string; onClose: () => void };
type Scope = "design" | "session";

const PREVIEW_DELAY_MS = 400;

function normalize(value: string | null | undefined): string | null {
  return value ? value.toLowerCase() : null;
}

export function ProtocolDesignPanel({ protocolId, onClose }: Props) {
  const t = useTranslations("documentStudio.protocolDesign");
  const tStudio = useTranslations("documentStudio");
  const tTemplates = useTranslations("templates.studio");
  const tCommon = useTranslations("common");
  const headingId = useId();
  const [panel, setPanel] = useState<ProtocolDesign | null>(null);
  const [failed, setFailed] = useState(false);
  const [changes, setChanges] = useState<QuickChanges>({});
  const [scope, setScope] = useState<Scope>("design");
  const [page, setPage] = useState<string | null>(null);
  const [previewError, setPreviewError] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const accept = useCallback((loaded: ProtocolDesign) => {
    setPanel(loaded);
    setChanges({});
    // Darf die geltende Gestaltung nicht geändert werden, bleibt nur die eigene Kopie
    setScope(loaded.can_apply ? "design" : "session");
  }, []);

  const load = useCallback(() => {
    setFailed(false);
    studioApi
      .protocolDesign(protocolId)
      .then(accept)
      .catch(() => setFailed(true));
  }, [protocolId, accept]);

  useEffect(() => {
    load();
  }, [load]);

  const content = useMemo(() => (panel ? applyQuickChanges(panel.content, changes) : null), [panel, changes]);
  const dirty = Object.keys(changes).length > 0;

  // Live-Vorschau des echten Protokolls mit dem geänderten Stand (erste Seite, verzögert)
  const previewRun = useRef(0);
  useEffect(() => {
    if (!panel || !content) return;
    const run = ++previewRun.current;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      previewDocument({ document_type: "protocol", protocol_id: protocolId, template_id: panel.design.template_id, content, data_mode: "data" }, 1, controller.signal)
        .then((result) => {
          if (run !== previewRun.current) return;
          setPage(result.pages[0] ?? null);
          setPreviewError("");
        })
        .catch((reason) => {
          if (!controller.signal.aborted) setPreviewError(apiErrorMessage(reason, tStudio("preview.failed")));
        });
    }, page ? PREVIEW_DELAY_MS : 0);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
    // page nur für die erste Vorschau ohne Verzögerung; tStudio ist unveränderlich
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [panel, content, protocolId]);

  const overrides = content?.settings.brand_overrides ?? {};
  const brandPrimary = normalize(panel?.brand_colors[0]);
  const swatches = useMemo(
    () => (panel?.brand_colors ?? []).map((value) => value.toLowerCase()).filter((value, index, all) => all.indexOf(value) === index),
    [panel?.brand_colors]
  );
  const primary = normalize(overrides.primary) ?? brandPrimary;

  function change(patch: QuickChanges) {
    setNotice("");
    setError("");
    setChanges((current) => {
      const next: QuickChanges = { ...current, ...patch, sections: { ...(current.sections ?? {}), ...(patch.sections ?? {}) } };
      // Zurück auf den geladenen Stand: keine offene Änderung
      if (panel) {
        const loaded = panel.content.settings.brand_overrides ?? {};
        if (next.appearance_base !== undefined && (next.appearance_base ?? null) === (loaded.appearance_base ?? null)) delete next.appearance_base;
        if (next.primary !== undefined && normalize(next.primary) === normalize(loaded.primary)) delete next.primary;
        for (const section of panel.sections) {
          if (next.sections && next.sections[section.id] === section.enabled) delete next.sections[section.id];
        }
      }
      if (next.sections && Object.keys(next.sections).length === 0) delete next.sections;
      return next;
    });
  }

  async function apply() {
    if (!panel) return;
    setBusy(true);
    setError("");
    try {
      const copyName = tTemplates("design.copyName", { name: panel.session_template.name, type: tStudio("docType.protocol") });
      const result = await studioApi.applyProtocolDesign(protocolId, {
        template_id: panel.design.template_id,
        scope,
        changes,
        copy_name: scope === "session" ? copyName : null,
      });
      const copied = result.design.template_id !== panel.design.template_id;
      accept(result);
      const message = copied ? t("appliedCopy", { copy: result.design.template_name, name: panel.session_template.name }) : t("applied");
      setNotice(message);
    } catch (reason) {
      // Stand hat sich geändert oder fremder Entwurf (409): neu laden, Meldung bleibt stehen
      if (reason instanceof ApiError && reason.status === 409) load();
      setError(apiErrorMessage(reason, t("applyFailed")));
    } finally {
      setBusy(false);
    }
  }

  const designName = panel ? templateDisplayName(tStudio, { name: panel.design.template_name, origin: panel.design.template_origin, system_key: panel.design.template_system_key }) : "";
  const sessionName = panel?.session_template.name ?? "";
  const othersCount = panel ? panel.design.used_in.filter((ref) => ref.id !== panel.session_template.id).length : 0;
  const shared = !!panel && !panel.design.owned;
  const blocked = !!panel && (scope === "design" ? !panel.can_apply : !panel.can_customize);

  const footer = (
    <div className="modal-footer-actions">
      <button type="button" className="button-secondary" onClick={onClose}>{tCommon("cancel")}</button>
      <button type="button" className="button-primary" disabled={!panel || !dirty || busy || blocked} onClick={() => void apply()}>
        {busy ? t("applying") : t("apply")}
      </button>
    </div>
  );

  // 1.17 (Design «Popups im Editor»): L mit Vorschau links und Einstellungen rechts statt Seitenpanel
  return (
    <Modal
      open
      size="l"
      icon={<StudioIcon name="design" size={18} />}
      onClose={onClose}
      eyebrow={t("eyebrow")}
      title={t("title")}
      description={t("subtitle")}
      footerStart={panel?.design.editable ? (
        <a className="protocol-design-designer-link" href={`/documents/templates/${panel.design.template_id}`} target="_blank" rel="noopener noreferrer">
          {t("openDesigner")} <span aria-hidden="true">↗</span>
        </a>
      ) : undefined}
      footer={footer}
      className="protocol-design-panel"
    >
      {!panel ? (
        <LoadState failed={failed} onRetry={load} loadingLabel={tStudio("common.loading")} />
      ) : (
        <div className="protocol-design-body">
          <div className="protocol-design-preview" aria-live="polite" aria-busy={!page && !previewError}>
            {page ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={page} alt={tStudio("preview.pageAlt", { page: 1 })} />
            ) : previewError ? null : (
              <span className="muted">{tStudio("preview.loading")}</span>
            )}
            {previewError ? <StatusBanner tone="error" message={previewError} /> : null}
          </div>
          <div className="protocol-design-settings">

          <div className="protocol-design-group">
            <span className="field-label" id={`${headingId}-style`}>{t("style")}</span>
            <div className="protocol-design-styles" role="radiogroup" aria-labelledby={`${headingId}-style`}>
              <button type="button" role="radio" aria-checked={!overrides.appearance_base} className={!overrides.appearance_base ? "protocol-design-style protocol-design-style-active" : "protocol-design-style"} onClick={() => change({ appearance_base: null })}>
                <span className="protocol-design-style-brand" aria-hidden="true">
                  <StudioIcon name="design" size={20} />
                </span>
                <span>{tStudio("simple.look.fromBrand")}</span>
              </button>
              {panel.styles.map((key) => (
                <button key={key} type="button" role="radio" aria-checked={overrides.appearance_base === key} className={overrides.appearance_base === key ? "protocol-design-style protocol-design-style-active" : "protocol-design-style"} title={tStudio(`appearance.base.${key}.help`)} onClick={() => change({ appearance_base: key })}>
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={studioApi.exampleThumbnailUrl(key)} alt="" loading="lazy" />
                  <span>{tStudio(`appearance.base.${key}.name`)}</span>
                </button>
              ))}
            </div>
          </div>

          <div className="protocol-design-group">
            <span className="field-label" id={`${headingId}-color`}>{t("color")}</span>
            <div className="protocol-design-swatches" role="radiogroup" aria-labelledby={`${headingId}-color`}>
              {swatches.map((value) => {
                const active = primary === value;
                const isBrand = value === brandPrimary;
                const label = isBrand ? tStudio("simple.look.colorBrand") : value;
                return (
                  <button
                    key={value}
                    type="button"
                    role="radio"
                    aria-checked={active}
                    className={active ? "protocol-design-swatch protocol-design-swatch-active" : "protocol-design-swatch"}
                    // Laufzeitfarbe aus dem Erscheinungsbild
                    style={{ background: value }}
                    aria-label={label}
                    title={label}
                    onClick={() => change({ primary: isBrand ? null : value })}
                  >
                    {active ? <StudioIcon name="check" size={14} /> : null}
                  </button>
                );
              })}
            </div>
            {panel.brand_name ? <span className="field-help">{tStudio("simple.look.colorFromBrand", { name: panel.brand_name })}</span> : null}
          </div>

          <div className="protocol-design-group">
            <span className="field-label" id={`${headingId}-sections`}>{t("sections")}</span>
            <div className="protocol-design-chips" role="group" aria-labelledby={`${headingId}-sections`}>
              {panel.sections.map((section) => {
                const node = content?.body.find((item) => item.id === section.id);
                if (!node) return null;
                const on = node.enabled !== false;
                return (
                  <button key={section.id} type="button" aria-pressed={on} className={on ? "protocol-design-chip protocol-design-chip-on" : "protocol-design-chip"} onClick={() => change({ sections: { [section.id]: !on } })}>
                    {blockLabel(tStudio, section.block, node)}
                  </button>
                );
              })}
            </div>
            <span className="field-help">{t("sectionsHelp")}</span>
          </div>

          {shared && panel.can_apply && panel.can_customize ? (
            <div className="protocol-design-group">
              <span className="field-label" id={`${headingId}-scope`}>{t("scope")}</span>
              <div className="protocol-design-scopes" role="radiogroup" aria-labelledby={`${headingId}-scope`}>
                <button type="button" role="radio" aria-checked={scope === "design"} className={scope === "design" ? "protocol-design-scope protocol-design-scope-active" : "protocol-design-scope"} onClick={() => setScope("design")}>
                  <span className="protocol-design-scope-title">{t("scopeDesign", { design: designName })}</span>
                  <span className="protocol-design-scope-hint">
                    {panel.design.source !== "protocol_template" ? t("scopeDesignDefault") : t("scopeDesignHint", { count: othersCount + 1 })}
                  </span>
                </button>
                <button type="button" role="radio" aria-checked={scope === "session"} className={scope === "session" ? "protocol-design-scope protocol-design-scope-active" : "protocol-design-scope"} onClick={() => setScope("session")}>
                  <span className="protocol-design-scope-title">{t("scopeSession", { name: sessionName })}</span>
                  <span className="protocol-design-scope-hint">{t("scopeSessionHint", { design: designName })}</span>
                </button>
              </div>
            </div>
          ) : null}

          <div className={shared && scope === "design" ? "protocol-design-note protocol-design-note-warning" : "protocol-design-note"} role="note">
            <div>
              <p>
                {scope === "session" && shared
                  ? panel.design.template_origin === "system"
                    ? t("systemDesign", { design: designName, name: sessionName })
                    : !panel.can_apply && panel.draft !== "foreign" && panel.draft !== "shared"
                      ? t("sharedNoRight", { design: designName, name: sessionName })
                      : t("appliesCopy", { design: designName, name: sessionName })
                  : shared
                    ? t("appliesShared", { design: designName })
                    : t("appliesTo", { name: sessionName })}
              </p>
              {shared && scope === "design" ? <SessionDesignUsage design={panel.design} sessionTemplateId={panel.session_template.id} /> : null}
            </div>
          </div>

          {panel.draft === "own" && scope === "design" ? <StatusBanner tone="info" message={t("draftOwn")} /> : null}
          {panel.draft === "foreign" ? <StatusBanner tone="warning" message={t("draftForeign", { name: sessionName })} /> : null}
          {panel.draft === "shared" ? <StatusBanner tone="warning" message={t("draftShared", { name: sessionName })} /> : null}
          {error ? <StatusBanner tone="error" message={error} /> : null}
          {notice ? <StatusBanner tone="success" message={notice} /> : null}
          </div>
        </div>
      )}
    </Modal>
  );
}
