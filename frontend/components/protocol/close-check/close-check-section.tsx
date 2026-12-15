"use client";

import "@/app/styles/close-check.css";

import { useId, useState } from "react";
import { useTranslations } from "next-intl";

import { CloseCheckList, CloseCheckLoading } from "@/components/protocol/close-check/close-check-list";
import type { CloseCheckHost } from "@/components/protocol/close-check/close-check-card";
import { useCloseCheck } from "@/components/protocol/close-check/use-close-check";

// Zeile «n Hinweise» im Dialog «Protokoll abschliessen» (Design Nr. 22): ruhig, neutral gerahmt, standardmässig
// zugeklappt; die Hauptentscheidung bleibt sichtbar. Nie blockierend: ohne Recht, bei Fehler oder nach dem
// Abschluss fehlt die Zeile, «Protokoll abschliessen» bleibt in jedem Zustand bedienbar.

type Props = { protocolId: string; active: boolean; host: Omit<CloseCheckHost, "protocolId"> };

export function CloseCheckDialogSection({ protocolId, active, host }: Props) {
  const t = useTranslations("protocols.editor.closeCheck");
  const check = useCloseCheck(protocolId, active);
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  const { state } = check;

  if (state.status === "unavailable") return null;
  if (state.status === "loading") return <CloseCheckLoading note={t("loadingNote")} />;
  if (state.status === "error") {
    return (
      <div className="close-check-row close-check-row-quiet" role="status">
        <span>{t("error")}</span>
        <button type="button" className="button-ghost" onClick={() => void check.refresh()}>
          {t("again")}
        </button>
      </div>
    );
  }

  if (state.status !== "ready") return null;
  const { result } = state;
  const total = result.findings.length;
  if (total === 0 && result.decided.length === 0 && check.muted.length === 0) {
    return (
      <div className="close-check-row close-check-row-clean" role="status">
        <span><strong>{t("clean.title")}</strong> · {t("clean.text")}</span>
      </div>
    );
  }
  const parts = [
    result.counts.incomplete > 0 ? t("part.incomplete", { count: result.counts.incomplete }) : null,
    result.counts.suggestion > 0 ? t("part.suggestion", { count: result.counts.suggestion }) : null,
  ].filter(Boolean).join(" · ");

  return (
    <section className="close-check-dialog" aria-label={t("title")}>
      <button type="button" className="close-check-row close-check-toggle" aria-expanded={open} aria-controls={bodyId} onClick={() => setOpen((value) => !value)}>
        <span className="close-check-row-text">
          <strong>{total > 0 ? t("summary", { count: total }) : t("summaryNone")}</strong>
          <small>{open ? t("noteDialog") : parts || t("noteDialog")}</small>
        </span>
        <span className="close-check-row-go">{open ? t("hide") : t("show")}</span>
      </button>
      {open ? (
        <div id={bodyId} className="close-check-dialog-body">
          <CloseCheckList check={check} host={{ ...host, protocolId }} />
        </div>
      ) : null}
    </section>
  );
}
