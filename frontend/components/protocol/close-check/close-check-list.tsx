"use client";

import { useId, useState } from "react";
import { useTranslations } from "next-intl";

import { CloseCheckCard, type CloseCheckHost } from "@/components/protocol/close-check/close-check-card";
import { CloseCheckConfidential } from "@/components/protocol/close-check/close-check-confidential";
import type { CloseCheckController } from "@/components/protocol/close-check/use-close-check";
import { Skeleton } from "@/components/ui/skeleton";
import { limitFindings, type CloseCheckDecided, type CloseCheckFinding } from "@/lib/close-check/api";
import { formatDate } from "@/lib/utils/format";

// Gruppen «Unvollständig» / «Vorschläge» (höchstens 5 Karten offen, der Rest hinter «weitere n anzeigen»),
// eingeklappte Zeile «n ignoriert» mit Rückgängig und «ausgeschaltete Arten» (je Person). Gemeinsam für
// Dialog und Seitenbereich.

type Props = { check: CloseCheckController; host: CloseCheckHost };

function decidedBy(row: CloseCheckDecided): string {
  return typeof row.decided_by === "object" && row.decided_by ? row.decided_by.name ?? "" : "";
}

export function CloseCheckList({ check, host }: Props) {
  const t = useTranslations("protocols.editor.closeCheck");
  const [expanded, setExpanded] = useState(false);
  const [ignoredOpen, setIgnoredOpen] = useState(false);
  const groupId = useId();
  const result = check.state.result;
  if (!result) return null;

  const { shown, hidden } = limitFindings(result.findings, expanded);
  const ignored = result.decided.filter((row) => row.decision === "ignored");
  const groups: { id: "incomplete" | "suggestion"; items: CloseCheckFinding[] }[] = [
    { id: "incomplete", items: shown.filter((item) => item.group === "incomplete") },
    { id: "suggestion", items: shown.filter((item) => item.group === "suggestion") },
  ];
  const clean = result.findings.length === 0;

  return (
    <div className="close-check-list">
      <CloseCheckConfidential check={check} />

      {clean && ignored.length === 0 && check.muted.length === 0 ? (
        <div className="close-check-clean" role="status">
          <strong>{t("clean.title")}</strong>
          <span>{t("clean.text")}</span>
        </div>
      ) : null}
      {clean && (ignored.length > 0 || check.muted.length > 0) ? (
        <div className="close-check-clean" role="status">
          <strong>{t("clean.titleOpen")}</strong>
        </div>
      ) : null}

      {groups.map((group) =>
        group.items.length === 0 ? null : (
          <section key={group.id} className="close-check-group" aria-labelledby={`${groupId}-${group.id}`}>
            <h3 className="close-check-group-head" id={`${groupId}-${group.id}`}>
              {t(`group.${group.id}`)}
              <span className="close-check-group-count">{result.counts[group.id]}</span>
            </h3>
            <ul className="close-check-cards">
              {group.items.map((finding) => (
                <CloseCheckCard key={finding.key} finding={finding} check={check} host={host} />
              ))}
            </ul>
          </section>
        ),
      )}

      {hidden > 0 || expanded ? (
        <button type="button" className="button-ghost close-check-more" aria-expanded={expanded} onClick={() => setExpanded((value) => !value)}>
          {expanded ? t("fewer") : t("more", { count: hidden })}
        </button>
      ) : null}

      {ignored.length > 0 ? (
        <section className="close-check-ignored">
          <button type="button" className="close-check-fold" aria-expanded={ignoredOpen} onClick={() => setIgnoredOpen((value) => !value)}>
            <span className="close-check-fold-mark" aria-hidden="true">{ignoredOpen ? "▾" : "▸"}</span>
            {t("ignored.title", { count: ignored.length })}
          </button>
          {ignoredOpen ? (
            <ul className="close-check-ignored-list">
              {ignored.map((row) => (
                <li key={row.key}>
                  <span className="close-check-ignored-text">
                    <strong>{t(`rule.${row.rule}`)}</strong>
                    {row.excerpt ? <span> · {row.excerpt}</span> : null}
                    <small>
                      {decidedBy(row)
                        ? t("ignored.by", { name: decidedBy(row), date: row.decided_at ? formatDate(row.decided_at) : "" })
                        : t("ignored.byYou", { date: row.decided_at ? formatDate(row.decided_at) : "" })}
                    </small>
                  </span>
                  <button type="button" className="button-ghost" disabled={check.busy.has(row.key)} onClick={() => void check.undo(row.key)}>
                    {t("undo")}
                  </button>
                </li>
              ))}
              <li className="close-check-ignored-note">{t("ignored.note")}</li>
            </ul>
          ) : null}
        </section>
      ) : null}

      {check.muted.length > 0 ? (
        <section className="close-check-muted" aria-label={t("muted.title")}>
          <p className="close-check-muted-title">{t("muted.title")}</p>
          <ul className="close-check-ignored-list">
            {check.muted.map((rule) => (
              <li key={rule}>
                <span className="close-check-ignored-text"><strong>{t(`rule.${rule}`)}</strong></span>
                <button type="button" className="button-ghost" onClick={() => void check.unmute(rule)}>
                  {t("muted.enable")}
                </button>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

/** Ladezustand: der Dialog bleibt sofort bedienbar, nur eine Zeile ist ein Platzhalter. */
export function CloseCheckLoading({ note }: { note: string }) {
  const t = useTranslations("protocols.editor.closeCheck");
  return (
    <div className="close-check-loading" role="status" aria-busy="true">
      <Skeleton variant="line" />
      <span className="visually-hidden">{t("loading")}</span>
      <small>{note}</small>
    </div>
  );
}
