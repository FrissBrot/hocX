"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate, formatDateTime } from "@/lib/utils/format";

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
};

// Mandanten-Einstellungen → Datenschutz: Auftragsbearbeitungsvertrag (AVV) ansehen, herunterladen,
// annehmen, Verlauf. Angeboten wird er erst, wenn der Betreiber eine Version veröffentlicht hat;
// eine fehlende Annahme sperrt nichts (LEG-003).
export function DpaSection({ initialState, autoOpen = false }: { initialState: DpaState; autoOpen?: boolean }) {
  const t = useTranslations("tenantSettings.dpa");
  const locale = useLocale();
  const toast = useToast();
  const confirm = useConfirm();
  const [state, setState] = useState(initialState);
  // autoOpen: aus dem Popup bzw. der Mail («Ansehen und annehmen»), nur solange noch offen
  const [viewing, setViewing] = useState(autoOpen && initialState.pending);
  const [busy, setBusy] = useState(false);
  const current = state.current;

  async function accept() {
    if (!current || busy) return;
    const ok = await confirm({
      message: t("acceptConfirm", { version: current.version }),
      confirmLabel: t("acceptButton"),
    });
    if (!ok) return;
    setBusy(true);
    try {
      setState(await browserApiFetch<DpaState>("/api/dpa/accept", { method: "POST", body: JSON.stringify({ version_id: current.id }) }));
      setViewing(false);
      toast(t("accepted"), "success");
    } catch (error) {
      toast(error instanceof Error ? error.message : t("acceptFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card docverify-card settings-anchor" id="privacy-dpa">
      <div className="docverify-card-head">
        <h2 className="docverify-heading">{t("title")}</h2>
        {current ? (
          <Badge variant={state.accepted_current ? "success" : "warning"}>{state.accepted_current ? t("statusAccepted") : t("statusPending")}</Badge>
        ) : null}
      </div>
      <p className="muted">{t("intro")}</p>
      {!current ? (
        <p className="muted">{t("notAvailable")}</p>
      ) : (
        <>
          {state.pending ? (
            <StatusBanner tone="neutral" message={state.history.length > 0 ? t("pendingNewVersion", { version: current.version }) : t("pendingFirst")} />
          ) : null}
          <p>
            <strong>{current.title}</strong>
            <br />
            <span className="muted">{t("versionLine", { version: current.version, date: formatDate(current.valid_from) })}</span>
          </p>
          <div className="table-actions table-actions-start">
            <button type="button" className="button-secondary" onClick={() => setViewing(true)}>{t("viewButton")}</button>
            <a className="button-secondary" href={`/api/dpa/${current.id}/document`} download>{t("downloadButton")}</a>
            {state.pending ? (
              <button type="button" className="button-primary" disabled={busy} onClick={() => void accept()}>{t("acceptButton")}</button>
            ) : null}
          </div>
        </>
      )}

      {state.history.length > 0 ? (
        <>
          <h3 className="docverify-heading">{t("historyTitle")}</h3>
          <DataTable columns={[t("columns.version"), t("columns.acceptedAt"), t("columns.account"), t("columns.role"), t("columns.document")]} emptyMessage={t("historyEmpty")}>
            {state.history.map((item) => (
              <tr key={item.version_id}>
                <td>{item.version}</td>
                <td>{formatDateTime(item.accepted_at, locale)}</td>
                <td>{item.accepted_by_name ?? t("accountGone")}</td>
                <td>{item.accepted_role}</td>
                <td>
                  <a className="button-secondary" href={`/api/dpa/${item.version_id}/document`} download aria-label={t("downloadVersion", { version: item.version })}>
                    {t("downloadButton")}
                  </a>
                </td>
              </tr>
            ))}
          </DataTable>
        </>
      ) : null}

      <Modal
        open={viewing && !!current}
        onClose={() => setViewing(false)}
        title={current ? t("viewTitle", { version: current.version }) : t("title")}
        size="wide"
      >
        {current ? (
          <div className="grid">
            {/* Text als reiner Text (kein HTML aus Daten): Markdown bleibt lesbar */}
            <div className="dpa-document" tabIndex={0} role="document" aria-label={current.title}>{current.body_markdown}</div>
            <p className="field-help">{t("hashLine", { hash: current.content_sha256 })}</p>
            <div className="modal-actions">
              <a className="button-secondary" href={`/api/dpa/${current.id}/document`} download>{t("downloadButton")}</a>
              {state.pending ? (
                <button type="button" className="button-primary" disabled={busy} onClick={() => void accept()}>{t("acceptButton")}</button>
              ) : null}
            </div>
          </div>
        ) : null}
      </Modal>
    </section>
  );
}
