"use client";

import type { Route } from "next";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate } from "@/lib/utils/format";

export type LegalNotices = {
  dpa: { version_id: string; version: string; title: string; valid_from: string; previous_version: string | null; change_summary?: string | null } | null;
  subprocessors: { id: string; notified_at: string; effective_date: string | null; message: string | null; url: string | null } | null;
};

export const DPA_REVIEW_HREF = "/tenant-settings/privacy?dpa=review";
const LATER_KEY = "hocx.legalNotice.dpaLater";

// Einmal je Seitenaufruf und Mandant fragen: die App-Shell wird bei jeder Navigation neu montiert.
let checkedTenant: string | null = null;
let pending: { tenant: string; promise: Promise<LegalNotices> } | null = null;

/** «Später» gilt nur für diese Browser-Sitzung: beim nächsten Öffnen von hocX erscheint das
 * Popup wieder, bis der Verein angenommen hat. Speicher nicht verfügbar → das Popup kommt wieder. */
export function laterKey(tenantId: string, versionId: string) {
  return `${LATER_KEY}.${tenantId}.${versionId}`;
}

function snoozed(tenantId: string, versionId: string): boolean {
  try {
    return window.sessionStorage.getItem(laterKey(tenantId, versionId)) === "1";
  } catch {
    return false;
  }
}

function snooze(tenantId: string, versionId: string) {
  try {
    window.sessionStorage.setItem(laterKey(tenantId, versionId), "1");
  } catch {
    // ohne Speicher erscheint das Popup beim nächsten Seitenaufruf wieder - gewollt
  }
}

/** Nur für Tests: Stand «noch nicht gefragt» wiederherstellen. */
export function resetLegalNoticeCheck() {
  checkedTenant = null;
  pending = null;
}

/**
 * Hinweise des Betreibers beim Öffnen (1.10, nur Vereins-Admins mit settings.manage):
 * neue AVV-Version («Ansehen und annehmen» / «Später», kommt wieder bis angenommen) und einmalig
 * eine geänderte Liste der Unterauftragsbearbeiter (Schliessen = zur Kenntnis genommen).
 */
export function LegalNoticePrompt({ tenantId, enabled, pathname, tenantName }: { tenantId: string | null; enabled: boolean; pathname: string; tenantName: string }) {
  const t = useTranslations("settings.legalNotice");
  const router = useRouter();
  const [notices, setNotices] = useState<LegalNotices | null>(null);
  const [step, setStep] = useState<"dpa" | "subprocessors" | null>(null);
  const onPrivacyPage = pathname.startsWith("/tenant-settings/privacy");

  useEffect(() => {
    if (!enabled || !tenantId || checkedTenant === tenantId) return;
    // Kein Abbruch beim Aufräumen: im Strict Mode (Entwicklung) läuft der Effekt zweimal; ein
    // abgebrochener erster Abruf liesse das Popup sonst nie erscheinen. Der Abruf je Mandant wird
    // geteilt, angezeigt wird nur in der noch montierten Instanz.
    let active = true;
    if (!pending || pending.tenant !== tenantId) {
      pending = { tenant: tenantId, promise: browserApiFetch<LegalNotices>("/api/legal-notices") };
    }
    const current = pending;
    current.promise
      .then((data) => {
        if (!active) return;
        checkedTenant = tenantId;
        setNotices(data);
        if (data.dpa && !onPrivacyPage && !snoozed(tenantId, data.dpa.version_id)) setStep("dpa");
        else if (data.subprocessors) setStep("subprocessors");
      })
      .catch(() => {
        // Hinweis ist Komfort: ohne Antwort beim nächsten Seitenaufruf neu versuchen
        if (pending === current) pending = null;
      });
    return () => {
      active = false;
    };
    // Nur beim ersten Öffnen je Mandant; ein Pfadwechsel löst keinen neuen Abruf aus.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, tenantId]);

  const next = useCallback(() => setStep(notices?.subprocessors ? "subprocessors" : null), [notices]);

  const later = useCallback(() => {
    if (tenantId && notices?.dpa) snooze(tenantId, notices.dpa.version_id);
    next();
  }, [next, notices, tenantId]);

  const review = useCallback(() => {
    if (tenantId && notices?.dpa) snooze(tenantId, notices.dpa.version_id);
    setStep(null);
    router.push(DPA_REVIEW_HREF as Route);
  }, [notices, router, tenantId]);

  const acknowledge = useCallback(() => {
    const notice = notices?.subprocessors;
    setStep(null);
    if (!notice) return;
    // Einmalig: Schliessen gilt als zur Kenntnis genommen. Scheitert der Aufruf, kommt der Hinweis
    // beim nächsten Öffnen wieder.
    void browserApiFetch("/api/legal-notices/subprocessors/ack", { method: "POST", body: JSON.stringify({ id: notice.id }) }).catch(() => undefined);
  }, [notices]);

  if (!notices || step === null) return null;

  if (step === "dpa" && notices.dpa) {
    const dpa = notices.dpa;
    return (
      <Modal open onClose={later} title={t("dpa.title", { version: dpa.version })}>
        <div className="grid">
          <p>{t("dpa.intro", { tenant: tenantName, version: dpa.version, date: formatDate(dpa.valid_from) })}</p>
          {dpa.change_summary ? (
            <div className="grid">
              <span className="field-label">{t("dpa.changes")}</span>
              <p className="legal-notice-message">{dpa.change_summary}</p>
            </div>
          ) : null}
          <p className="muted">
            {dpa.previous_version ? t("dpa.previous", { version: dpa.previous_version }) : t("dpa.noPrevious")}
          </p>
          <p className="field-help">{t("dpa.noLock")}</p>
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={later}>{t("dpa.later")}</button>
            <button type="button" className="button-primary" onClick={review}>{t("dpa.review")}</button>
          </div>
        </div>
      </Modal>
    );
  }

  if (step === "subprocessors" && notices.subprocessors) {
    const sub = notices.subprocessors;
    return (
      <Modal open onClose={acknowledge} title={t("subprocessors.title")}>
        <div className="grid">
          <p>{t("subprocessors.intro", { tenant: tenantName })}</p>
          {sub.effective_date ? <p><strong>{t("subprocessors.effective", { date: formatDate(sub.effective_date) })}</strong></p> : null}
          {sub.message ? (
            <div className="grid">
              <span className="field-label">{t("subprocessors.messageLabel")}</span>
              <p className="legal-notice-message">{sub.message}</p>
            </div>
          ) : null}
          <p className="field-help">{t("subprocessors.hint")}</p>
          <div className="modal-actions">
            {sub.url ? (
              <a className="button-secondary" href={sub.url} target="_blank" rel="noopener noreferrer">{t("subprocessors.view")}</a>
            ) : null}
            <button type="button" className="button-primary" onClick={acknowledge}>{t("subprocessors.acknowledge")}</button>
          </div>
        </div>
      </Modal>
    );
  }
  return null;
}
