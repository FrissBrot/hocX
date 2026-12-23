"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate, formatDateTime } from "@/lib/utils/format";

import { PrivacyCallout, PrivacyCard, PrivacyFacts } from "./privacy-shared";

export type DpaVersion = {
  id: string;
  version: string;
  valid_from: string;
  title: string;
  body_markdown: string;
  /** «Was ist neu?» (1.10), kurze Änderungsübersicht des Betreibers */
  change_summary?: string | null;
  content_sha256: string;
  published_at: string | null;
};

export type DpaAcceptance = {
  version_id: string;
  version: string;
  title: string;
  accepted_at: string;
  accepted_by_name: string | null;
  accepted_role: string;
  content_sha256: string;
};

export type DpaState = {
  available: boolean;
  current: DpaVersion | null;
  accepted_current: boolean;
  pending: boolean;
  history: DpaAcceptance[];
  /** Öffentliche Liste der Unterauftragsbearbeiter (1.11), ohne Website-Domain null */
  subprocessors_url?: string | null;
};

const STANDARD_ROLES = new Set(["admin", "president", "writer", "kassier", "reader"]);

// Mandanten-Einstellungen → Datenschutz › «Vertrag & Hinweise» (Design 2026-11-30): Auftragsbearbeitungsvertrag
// (AVV) mit Stand, Version, Annahme, Ansehen/Herunterladen/Annehmen und Verlauf der Annahmen. Backend
// routes/dpa.py (Annahme mit Step-up, Audit); Hinweis-Popup beim Öffnen: legal-notice-prompt.tsx.
// Angeboten wird er erst, wenn der Betreiber eine Version veröffentlicht hat; eine fehlende Annahme
// sperrt nichts (LEG-003).
export function DpaSection({ initialState, autoOpen = false, onChange }: { initialState: DpaState; autoOpen?: boolean; onChange?: (state: DpaState) => void }) {
  const t = useTranslations("tenantSettings.dpa");
  const tNav = useTranslations("nav");
  const locale = useLocale();
  const toast = useToast();
  const confirm = useConfirm();
  const [state, setState] = useState(initialState);
  // autoOpen: aus dem Popup bzw. der Mail («Ansehen und annehmen»), nur solange noch offen
  const [viewing, setViewing] = useState(autoOpen && initialState.pending);
  const [busy, setBusy] = useState(false);
  const current = state.current;
  const acceptance = current ? state.history.find((item) => item.version_id === current.id) ?? null : null;
  // Zuletzt angenommene andere Version (für «Was ist neu?»)
  const previous = current ? state.history.find((item) => item.version_id !== current.id) ?? null : null;

  /** Standardrollen übersetzt, eigene Rollen wie gespeichert (Nachweis). */
  function roleLabel(value: string): string {
    return value
      .split(", ")
      .map((part) => (STANDARD_ROLES.has(part) ? tNav(`roles.${part}`) : part))
      .join(", ");
  }

  async function accept() {
    if (!current || busy) return;
    const ok = await confirm({
      title: t("acceptTitle"),
      message: t("acceptConfirm", { version: current.version }),
      confirmLabel: t("acceptButton"),
    });
    if (!ok) return;
    setBusy(true);
    try {
      // Step-up (frische Anmeldung) fragt browserApiFetch bei Bedarf selbst ab
      const next = await browserApiFetch<DpaState>("/api/dpa/accept", { method: "POST", body: JSON.stringify({ version_id: current.id }) });
      setState(next);
      onChange?.(next);
      setViewing(false);
      toast(t("accepted"), "success");
    } catch (error) {
      toast(error instanceof Error ? error.message : t("acceptFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  // Liste der Unterauftragsbearbeiter (öffentliche Seite): darauf verweist die Mitteilung des Betreibers
  const subprocessors = state.subprocessors_url ? (
    <PrivacyCallout
      tone="info"
      title={t("subprocessorsTitle")}
      action={<a className="button-secondary" href={state.subprocessors_url} target="_blank" rel="noopener noreferrer">{t("subprocessorsLink")}<span className="visually-hidden">{t("subprocessorsNewTab")}</span></a>}
    >
      {t("subprocessorsText")}
    </PrivacyCallout>
  ) : null;

  if (!current) {
    return (
      <div className="privacy-stack settings-anchor" id="privacy-dpa" data-search-anchor="privacy-dpa">
        <PrivacyCallout tone="info" title={t("cardTitle")}>{t("notAvailable")}</PrivacyCallout>
        {subprocessors}
      </div>
    );
  }

  return (
    <div className="privacy-stack settings-anchor" id="privacy-dpa" data-search-anchor="privacy-dpa">
      <PrivacyCard
        title={t("cardTitle")}
        actions={
          <>
            <button type="button" className="button-secondary" onClick={() => setViewing(true)}>{t("viewButton")}</button>
            <a className="button-icon" href={`/api/dpa/${current.id}/document`} download aria-label={t("downloadVersion", { version: current.version })} title={t("downloadVersion", { version: current.version })}>
              <ActionIcon name="download" />
            </a>
            {state.pending ? (
              <button type="button" className="button-primary" disabled={busy} onClick={() => void accept()}>{t("acceptButton")}</button>
            ) : null}
          </>
        }
      >
        <PrivacyFacts
          items={[
            {
              label: t("facts.status"),
              value: <Badge variant={state.accepted_current ? "success" : "warning"} dot>{state.accepted_current ? t("statusAccepted") : t("statusPending")}</Badge>,
            },
            { label: t("facts.version"), value: t("versionValue", { version: current.version, date: formatDate(current.valid_from) }) },
            {
              label: t("facts.acceptedBy"),
              value: acceptance ? t("acceptedByValue", { name: acceptance.accepted_by_name ?? t("accountGone"), role: roleLabel(acceptance.accepted_role) }) : "–",
              muted: !acceptance,
            },
            { label: t("facts.acceptedAt"), value: acceptance ? formatDateTime(acceptance.accepted_at, locale) : "–", muted: !acceptance },
          ]}
        />
      </PrivacyCard>

      {state.pending ? (
        <PrivacyCallout
          tone="warning"
          action={<button type="button" className="button-secondary" onClick={() => setViewing(true)}>{t("whatsNew")}</button>}
        >
          {state.history.length > 0 ? t("pendingNewVersion", { version: current.version }) : t("pendingFirst")}
        </PrivacyCallout>
      ) : null}

      {subprocessors}

      <PrivacyCard title={t("historyTitle")} count={state.history.length}>
        <DataTable columns={[t("columns.version"), { key: "acceptedAt", label: t("columns.acceptedAt") }, t("columns.account"), t("columns.role"), t("columns.document")]} emptyMessage={t("historyEmpty")}>
          {state.history.map((item) => (
            <tr key={item.version_id}>
              <td className="privacy-mono">{item.version}</td>
              <td className="num">{formatDateTime(item.accepted_at, locale)}</td>
              <td className={item.accepted_by_name ? undefined : "muted"}>{item.accepted_by_name ?? t("accountGone")}</td>
              <td className="muted">{roleLabel(item.accepted_role)}</td>
              <td>
                <a className="button-icon-soft" href={`/api/dpa/${item.version_id}/document`} download aria-label={t("downloadVersion", { version: item.version })} title={t("downloadVersion", { version: item.version })}>
                  <ActionIcon name="download" />
                </a>
              </td>
            </tr>
          ))}
        </DataTable>
      </PrivacyCard>

      <Modal
        open={viewing}
        onClose={() => setViewing(false)}
        title={t("viewTitle", { version: current.version })}
        description={t("validFrom", { date: formatDate(current.valid_from) })}
        size="wide"
      >
        <div className="grid">
          {current.change_summary ? (
            // «Was ist neu?» des Betreibers (dpa_version.change_summary, 1.10) als reiner Text
            <PrivacyCallout tone="info" title={t("whatsNewTitle", { version: current.version })}>
              <span className="legal-notice-message privacy-whats-new">{current.change_summary}</span>
              {state.pending && previous ? <span className="muted privacy-whats-new">{t("whatsNewPrevious", { previous: previous.version })}</span> : null}
            </PrivacyCallout>
          ) : state.pending && previous ? (
            <PrivacyCallout tone="info" title={t("whatsNewTitle", { version: current.version })}>
              {t("whatsNewText", { previous: previous.version })}
            </PrivacyCallout>
          ) : null}
          <span className="field-label">{t("documentLabel")}</span>
          {/* Text als reiner Text (kein HTML aus Daten): Markdown bleibt lesbar */}
          <div className="dpa-document" tabIndex={0} role="document" aria-label={current.title}>{current.body_markdown}</div>
          <PrivacyFacts stacked items={[{ label: t("hashLabel"), value: <span className="privacy-mono privacy-hash">{current.content_sha256}</span> }]} />
          <div className="modal-actions">
            <a className="button-secondary" href={`/api/dpa/${current.id}/document`} download>{t("downloadButton")}</a>
            {state.pending ? (
              <button type="button" className="button-primary" disabled={busy} onClick={() => void accept()}>{t("acceptButton")}</button>
            ) : null}
          </div>
        </div>
      </Modal>
    </div>
  );
}
