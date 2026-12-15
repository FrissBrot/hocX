"use client";

import "@/app/styles/editor-popups.css";
import "@/app/styles/close-check.css";

import { useTranslations } from "next-intl";

import { CloseCheckList, CloseCheckLoading } from "@/components/protocol/close-check/close-check-list";
import type { CloseCheckHost } from "@/components/protocol/close-check/close-check-card";
import { useCloseCheck } from "@/components/protocol/close-check/use-close-check";
import { SidePanel } from "@/components/ui/side-panel";
import { formatTime } from "@/lib/utils/format";

// «Protokoll prüfen» im Editor (Design Nr. 24): Seitenbereich ohne Abdunkelung, das Protokoll daneben bleibt
// bedienbar. Läuft nur auf Menüwahl und «Nochmals prüfen» (jede Prüfung ist ein POST). Die KI-Stufe («Genauer
// prüfen») folgt mit D3 und fehlt bis dahin ganz.

type Props = { protocolId: string; host: Omit<CloseCheckHost, "protocolId">; onClose: () => void };

export function CloseCheckPanel({ protocolId, host, onClose }: Props) {
  const t = useTranslations("protocols.editor.closeCheck");
  const check = useCloseCheck(protocolId, true);
  const { state } = check;

  return (
    <SidePanel
      title={t("title")}
      className="close-check-panel"
      onClose={onClose}
      header={
        <>
          <h2>{t("title")}</h2>
          {state.status === "ready" ? <small className="muted">{t("checkedAt", { time: formatTime(state.result.checked_at) })}</small> : null}
        </>
      }
      footer={
        <>
          <span className="muted">{t("noteEditor")}</span>
          <button type="button" className="button-secondary" disabled={check.refreshing || state.status === "loading"} onClick={() => void check.refresh()}>
            {t("again")}
          </button>
        </>
      }
    >
      <div className="close-check-panel-body" aria-busy={check.refreshing || undefined}>
        {state.status === "loading" ? <CloseCheckLoading note={t("loadingNoteEditor")} /> : null}
        {state.status === "unavailable" ? <p className="muted" role="status">{t("unavailable")}</p> : null}
        {state.status === "error" ? <p className="muted" role="alert">{t("error")}</p> : null}
        {state.status === "ready" ? <CloseCheckList check={check} host={{ ...host, protocolId }} /> : null}
      </div>
    </SidePanel>
  );
}
