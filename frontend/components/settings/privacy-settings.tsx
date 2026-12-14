"use client";

import { useEffect, useId, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { rovingKeyDown } from "@/lib/a11y/roving";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate, formatDateTime, formatFileSize } from "@/lib/utils/format";
import { ContextVisibilityModule } from "@/types/api";

import { DpaSection, type DpaState } from "./dpa-section";
import { FileVisibilitySettings } from "./file-visibility-settings";
import { PrivacyCallout, PrivacyCard, PrivacyIcon, type PrivacyTone } from "./privacy-shared";
import { activeRuleCount, RetentionSettings, RULE_TOTAL, type RetentionPolicy, type RetentionProposal } from "./retention-settings";
import { isExportActive, TenantDataExportPanel, type TenantDataExport } from "./tenant-data-export";

export type PrivacySettingsState = {
  statistics_per_person_public: boolean;
  privacy_notice_url: string | null;
  /** Anwesenheit pro Termin (1.16, Q6): Eingeladene sehen Zu-/Absagen der anderen */
  attendance_list_visible_to_invited?: boolean;
};

export type PrivacyTab = "contract" | "visibility" | "retention" | "export";
export const PRIVACY_TABS: PrivacyTab[] = ["contract", "visibility", "retention", "export"];

const API = "/api/privacy-settings";

// Alte Sprungmarken (Suche, Links) → Bereich der Seite
const ANCHOR_TABS: Record<string, PrivacyTab> = {
  "privacy-dpa": "contract",
  "privacy-notice": "contract",
  "privacy-statistics": "visibility",
  "file-visibility": "visibility",
  "retention-rules": "retention",
  "retention-proposals": "retention",
  "privacy-export": "export",
};

export function isPrivacyTab(value: unknown): value is PrivacyTab {
  return typeof value === "string" && (PRIVACY_TABS as string[]).includes(value);
}

/** Wie das Backend (privacy_settings._https_only): leer oder https:// mit Adresse, ohne Leerzeichen. */
export function isValidNoticeUrl(value: string): boolean {
  const trimmed = value.trim();
  if (trimmed === "") return true;
  if (/\s/.test(trimmed) || !trimmed.startsWith("https://")) return false;
  try {
    return new URL(trimmed).hostname !== "";
  } catch {
    return false;
  }
}

/** Startbereich: ausdrücklich gewählt, sonst offener Vertrag, sonst offene Vorschläge, sonst Vertrag. */
export function defaultPrivacyTab({ requested, dpa, proposals }: { requested?: string | null; dpa?: DpaState | null; proposals?: RetentionProposal[] | null }): PrivacyTab {
  if (isPrivacyTab(requested)) return requested;
  if (dpa?.pending) return "contract";
  if (proposals?.length) return "retention";
  return "contract";
}

type Props = {
  initialState: PrivacySettingsState;
  fileVisibility?: ContextVisibilityModule[] | null;
  dpa?: DpaState | null;
  /** ?dpa=review (Popup «Ansehen und annehmen», Mail): Vertragstext gleich geöffnet */
  dpaReview?: boolean;
  retention?: RetentionPolicy | null;
  proposals?: RetentionProposal[] | null;
  exports?: TenantDataExport[] | null;
  /** Gesamtexport nur mit data.export (Backend: _require_export_admin) */
  canExport?: boolean;
  tenantName?: string | null;
  initialTab?: string | null;
};

// Mandanten-Einstellungen → Datenschutz (nur Mandanten-Admins), Design 2026-11-30: vier Bereiche als
// Übersichtskarten, die zugleich Reiter sind (Vertrag & Hinweise, Sichtbarkeit, Aufbewahrung,
// Gesamtexport). Alle Bereiche bleiben gemountet (hidden), damit Eingaben beim Wechsel erhalten bleiben;
// der gewählte Bereich steht in ?tab= (Links aus Suche, Mails und dem AVV-Popup).
export function PrivacySettings({ initialState, fileVisibility, dpa, dpaReview = false, retention, proposals, exports, canExport = true, tenantName, initialTab }: Props) {
  const t = useTranslations("tenantSettings.privacy");
  const tDpa = useTranslations("tenantSettings.dpa");
  const tNav = useTranslations("nav");
  const locale = useLocale();
  const toast = useToast();
  const baseId = useId();
  const tabs = PRIVACY_TABS.filter((tab) => tab !== "retention" || retention).filter((tab) => tab !== "export" || canExport);
  const [tab, setTab] = useState<PrivacyTab>(() => {
    const start = dpaReview ? "contract" : defaultPrivacyTab({ requested: initialTab, dpa, proposals });
    return tabs.includes(start) ? start : "contract";
  });
  const [state, setState] = useState(initialState);
  const [busy, setBusy] = useState(false);
  const [noticeUrl, setNoticeUrl] = useState(initialState.privacy_notice_url ?? "");
  const [previewing, setPreviewing] = useState(false);
  const noticeUrlValid = isValidNoticeUrl(noticeUrl);
  // Zusammenfassungen für die Übersichtskarten
  const [dpaState, setDpaState] = useState(dpa ?? null);
  const [modules, setModules] = useState(fileVisibility ?? []);
  const [policy, setPolicy] = useState(retention ?? null);
  const [proposalCount, setProposalCount] = useState(proposals?.length ?? 0);
  const [exportList, setExportList] = useState(exports ?? []);

  // Sprungmarke aus älteren Links (#retention-rules …) wählt den passenden Bereich
  useEffect(() => {
    const anchor = window.location.hash.slice(1);
    const target = ANCHOR_TABS[anchor];
    if (!target || !tabs.includes(target)) return;
    if (!isPrivacyTab(initialTab)) setTab(target);
    window.requestAnimationFrame(() => document.getElementById(anchor)?.scrollIntoView({ block: "start" }));
    // Nur beim ersten Laden
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function select(next: PrivacyTab) {
    setTab(next);
    try {
      const url = new URL(window.location.href);
      url.searchParams.set("tab", next);
      url.searchParams.delete("dpa");
      url.hash = "";
      window.history.replaceState(window.history.state, "", url.toString());
    } catch {
      // Adresse ist nur Komfort (Neu laden, Teilen)
    }
  }

  async function save(changes: Partial<Record<keyof PrivacySettingsState, boolean | string>>) {
    setBusy(true);
    try {
      setState(await browserApiFetch<PrivacySettingsState>(API, { method: "PATCH", body: JSON.stringify(changes) }));
      toast(t("saved"), "success");
    } catch (error) {
      toast(error instanceof Error ? error.message : t("saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  // ── Übersicht ──
  type Summary = { status: string; tone: PrivacyTone; sub: string; badge?: number };
  function summary(id: PrivacyTab): Summary {
    if (id === "contract") {
      const current = dpaState?.current;
      if (!current) return { status: t("overview.contract.none"), tone: "neutral", sub: t("overview.contract.noneSub") };
      if (dpaState.accepted_current) {
        const acceptance = dpaState.history.find((item) => item.version_id === current.id);
        return {
          status: t("overview.contract.accepted"),
          tone: "success",
          sub: acceptance ? t("overview.contract.acceptedSub", { version: current.version, date: formatDate(acceptance.accepted_at) }) : t("overview.contract.versionSub", { version: current.version }),
        };
      }
      return {
        status: dpaState.history.length ? t("overview.contract.newVersion", { version: current.version }) : t("overview.contract.never"),
        tone: "warning",
        sub: t("overview.contract.pendingSub"),
      };
    }
    if (id === "visibility") {
      const audience = (key: ContextVisibilityModule["module"]) => {
        const module = modules.find((item) => item.module === key);
        return module ? t(`overview.visibility.audience.${module.audience}`) : "–";
      };
      return {
        status: state.statistics_per_person_public ? t("overview.visibility.statsAll") : t("overview.visibility.statsOwn"),
        tone: "info",
        sub: t("overview.visibility.sub", { album: audience("album"), abgabe: audience("abgabe") }),
      };
    }
    if (id === "retention") {
      const active = policy ? activeRuleCount(policy) : 0;
      return {
        status: active ? t("overview.retention.active", { count: active, total: RULE_TOTAL }) : t("overview.retention.none"),
        tone: active ? "success" : "neutral",
        sub: proposalCount ? t("overview.retention.proposals", { count: proposalCount }) : t("overview.retention.noProposals"),
        badge: proposalCount || undefined,
      };
    }
    const running = exportList.find(isExportActive);
    const ready = exportList.find((item) => item.status === "done");
    if (running) return { status: t("overview.export.running"), tone: "info", sub: t("overview.export.runningSub") };
    if (ready) return {
      status: t("overview.export.ready", { date: formatDateTime(ready.expires_at, locale) }),
      tone: "success",
      sub: t("overview.export.readySub", { size: formatFileSize(ready.size_bytes) }),
    };
    return { status: t("overview.export.none"), tone: "neutral", sub: t("overview.export.noneSub") };
  }

  const ICONS: Record<PrivacyTab, "contract" | "visibility" | "retention" | "export"> = { contract: "contract", visibility: "visibility", retention: "retention", export: "export" };
  const tabId = (id: PrivacyTab) => `${baseId}-tab-${id}`;
  const panelId = (id: PrivacyTab) => `${baseId}-panel-${id}`;

  const statsPublic = state.statistics_per_person_public;
  const STAT_ROWS: { role: "reader" | "writer" | "kassier" | "president" | "admin"; all: boolean }[] = [
    { role: "reader", all: statsPublic },
    { role: "writer", all: true },
    { role: "kassier", all: true },
    { role: "president", all: true },
    { role: "admin", all: true },
  ];
  const yesNo = (value: boolean) => <Badge variant={value ? "success" : "neutral"}>{value ? t("yes") : t("no")}</Badge>;
  const previewUrl = noticeUrlValid && noticeUrl.trim() ? noticeUrl.trim() : null;

  return (
    <div className="privacy-page">
      <div
        className="privacy-overview"
        role="tablist"
        aria-label={t("overview.label")}
        onKeyDown={(event) =>
          rovingKeyDown(event, { itemSelector: '[role="tab"]', onMove: (element) => isPrivacyTab(element.dataset.tab) && select(element.dataset.tab) })
        }
      >
        {tabs.map((id) => {
          const info = summary(id);
          const active = id === tab;
          return (
            <button
              key={id}
              type="button"
              role="tab"
              id={tabId(id)}
              data-tab={id}
              aria-selected={active}
              aria-controls={panelId(id)}
              tabIndex={active ? 0 : -1}
              className={active ? "privacy-overview-card privacy-overview-card-active" : "privacy-overview-card"}
              onClick={() => select(id)}
            >
              <span className="privacy-overview-head">
                <PrivacyIcon name={ICONS[id]} className="privacy-overview-icon" />
                <span className="privacy-overview-title">{t(`sections.${id}.title`)}</span>
                {info.badge ? <span className="privacy-overview-badge">{info.badge}</span> : null}
              </span>
              <span className={`privacy-overview-status privacy-tone-${info.tone}`}>
                <span className="privacy-overview-dot" aria-hidden="true" />
                {info.status}
              </span>
              <span className="privacy-overview-sub">{info.sub}</span>
            </button>
          );
        })}
      </div>

      {tabs.map((id) => (
        <div key={id} role="tabpanel" id={panelId(id)} aria-labelledby={`${panelId(id)}-title`} hidden={id !== tab} className="privacy-panel">
          <div className="privacy-panel-head">
            <h2 className="privacy-panel-title" id={`${panelId(id)}-title`}>{t(`sections.${id}.title`)}</h2>
            <p className="muted privacy-panel-desc prose">{id === "contract" ? tDpa("intro") : t(`sections.${id}.description`)}</p>
          </div>

          {id === "contract" ? (
            <div className="privacy-stack">
              {dpa ? <DpaSection initialState={dpa} autoOpen={dpaReview} onChange={setDpaState} /> : null}
              <PrivacyCard
                id="privacy-notice"
                title={t("noticeTitle")}
                description={t("noticeDescription")}
                actions={
                  <button type="button" className="button-secondary" disabled={!noticeUrlValid} onClick={() => setPreviewing(true)}>
                    {t("noticePreview")}
                  </button>
                }
              >
                <label className="field-stack">
                  <span className="field-label">{t("noticeUrl")}</span>
                  <input
                    type="url"
                    inputMode="url"
                    placeholder="https://"
                    value={noticeUrl}
                    maxLength={500}
                    aria-invalid={!noticeUrlValid || undefined}
                    onChange={(event) => setNoticeUrl(event.target.value)}
                  />
                  {!noticeUrlValid ? <span className="field-help">{t("noticeUrlInvalid")}</span> : null}
                  <span className="field-help">{t("noticeUrlHelp")}</span>
                </label>
                <div className="table-actions table-actions-start">
                  <button
                    type="button"
                    className="button-primary"
                    disabled={busy || noticeUrl.trim() === (state.privacy_notice_url ?? "") || !noticeUrlValid}
                    onClick={() => void save({ privacy_notice_url: noticeUrl.trim() })}
                  >
                    {t("noticeSave")}
                  </button>
                </div>
              </PrivacyCard>
            </div>
          ) : null}

          {id === "visibility" ? (
            <div className="privacy-stack">
              <PrivacyCard id="privacy-statistics" title={t("statisticsTitle")}>
                <Switch
                  checked={statsPublic}
                  disabled={busy}
                  label={t("statisticsPerPersonPublic")}
                  help={statsPublic ? t("statisticsOn") : t("statisticsOff")}
                  onChange={(checked) => void save({ statistics_per_person_public: checked })}
                />
              </PrivacyCard>
              <PrivacyCard id="privacy-attendance" title={t("attendanceTitle")}>
                <Switch
                  checked={state.attendance_list_visible_to_invited ?? true}
                  disabled={busy}
                  label={t("attendanceVisible")}
                  help={(state.attendance_list_visible_to_invited ?? true) ? t("attendanceVisibleOn") : t("attendanceVisibleOff")}
                  onChange={(checked) => void save({ attendance_list_visible_to_invited: checked })}
                />
              </PrivacyCard>
              <PrivacyCard title={t("statisticsWhoTitle")} description={t("statisticsWhoHint")}>
                <DataTable columns={[t("statisticsColumns.role"), t("statisticsColumns.own"), t("statisticsColumns.all")]}>
                  {STAT_ROWS.map((row) => (
                    <tr key={row.role}>
                      <td>{tNav(`roles.${row.role}`)}</td>
                      <td>{yesNo(true)}</td>
                      <td>{yesNo(row.all)}</td>
                    </tr>
                  ))}
                </DataTable>
              </PrivacyCard>
              {fileVisibility ? <FileVisibilitySettings initialModules={fileVisibility} onChange={setModules} /> : null}
            </div>
          ) : null}

          {id === "retention" && retention ? (
            <RetentionSettings
              initialPolicy={retention}
              initialProposals={proposals}
              onPolicyChange={setPolicy}
              onProposalsChange={(next) => setProposalCount(next.length)}
            />
          ) : null}

          {id === "export" ? <TenantDataExportPanel initialExports={exports} onExportsChange={setExportList} /> : null}
        </div>
      ))}

      <Modal open={previewing} onClose={() => setPreviewing(false)} title={t("noticePreviewTitle")} description={t("noticePreviewHint")}>
        <div className="privacy-notice-preview">
          <span className="privacy-notice-preview-label">{t("noticePreviewLabel")}</span>
          <p className="privacy-notice-preview-text prose">
            {tenantName ? t("noticePreviewResponsible", { tenant: tenantName }) : null}{" "}
            {previewUrl ? (
              <a href={previewUrl} target="_blank" rel="noopener noreferrer">{t("noticePreviewLink")}</a>
            ) : (
              <span className="muted">{t("noticePreviewDefault")}</span>
            )}
          </p>
        </div>
        {previewUrl ? <PrivacyCallout tone="info">{t("noticePreviewTarget", { url: previewUrl })}</PrivacyCallout> : null}
      </Modal>
    </div>
  );
}
