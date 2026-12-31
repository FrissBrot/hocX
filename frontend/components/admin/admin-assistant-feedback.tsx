"use client";

// Reiter «Rückmeldungen» der Konsole Assistent (1.19, Design Nr. 119): Daumen hoch/runter samt festen
// Gründen je Pfad, Ergebnis und Stufe über alle Mandanten. Nur Zahlen - nie Fragen, Texte oder
// Mandantennamen. Zeitraum 7/30/90 Tage, CSV der gezeigten Zahlen, Smartphone als Karten.
import { useCallback, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { StatusBanner } from "@/components/ui/status-banner";
import { TimeRangeTabs } from "@/components/ui/time-range-tabs";
import { browserApiFetch } from "@/lib/api/client";
import { ASSISTANT_API, ASSISTANT_FEEDBACK_REASONS, type AssistantFeedbackReason } from "@/lib/assistant/api";
import { formatInteger } from "@/lib/utils/format";

type Row = { path: string; outcome: string; stage: string; questions: number; up: number; down: number; reasons: Record<AssistantFeedbackReason, number> };
type Feedback = { days: number; up: number; down: number; rows: Row[] };

const RANGES = ["7d", "30d", "90d"] as const;
type Range = (typeof RANGES)[number];
const DAYS: Record<Range, number> = { "7d": 7, "30d": 30, "90d": 90 };

const OUTCOME_VARIANT: Record<string, BadgeVariant> = { answered: "success", error: "danger" };
const KNOWN_OUTCOMES = ["answered", "no_source", "refused", "greeting", "data_later", "data_off", "data_unfinished", "cancelled", "error"];

export function AdminAssistantFeedback() {
  const t = useTranslations("admin.assistant");
  const locale = useLocale();
  const n = (value: number) => formatInteger(value, locale);
  const [range, setRange] = useState<Range>("30d");
  const [data, setData] = useState<Feedback | null>(null);
  const [failed, setFailed] = useState(false);

  const load = useCallback((selected: Range) => {
    setData(null);
    setFailed(false);
    let cancelled = false;
    browserApiFetch<Feedback>(`${ASSISTANT_API.adminFeedback}?days=${DAYS[selected]}`)
      .then((result) => { if (!cancelled) setData(result); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => load(range), [load, range]);

  const outcomeLabel = (outcome: string) => (KNOWN_OUTCOMES.includes(outcome) ? t(`stats.outcome.${outcome}`) : outcome);
  const stageLabel = (stage: string) => (stage === "none" ? "–" : stage);
  const reasonsText = (row: Row) =>
    ASSISTANT_FEEDBACK_REASONS.filter((reason) => row.reasons[reason] > 0)
      .map((reason) => t("stats.feedbackReasonCount", { reason: t(`stats.feedbackReason.${reason}`), count: row.reasons[reason] }))
      .join(" · ") || "–";
  const rows = data?.rows ?? [];
  const total = rows.reduce((sum, row) => ({ q: sum.q + row.questions, up: sum.up + row.up, down: sum.down + row.down }), { q: 0, up: 0, down: 0 });

  // CSV nur der gezeigten Zahlen, im Browser erzeugt (keine Fragen, Texte oder Mandanten)
  function downloadCsv() {
    if (!data) return;
    const header = ["path", "outcome", "stage", "questions", "up", "down", ...ASSISTANT_FEEDBACK_REASONS];
    const lines = [header, ...rows.map((row) => [row.path, row.outcome, row.stage, row.questions, row.up, row.down, ...ASSISTANT_FEEDBACK_REASONS.map((reason) => row.reasons[reason])])]
      .map((line) => line.map((cell) => `"${String(cell).replace(/"/g, '""')}"`).join(","));
    const blob = new Blob([`${lines.join("\n")}\n`], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `hocx-assistent-rueckmeldungen-${data.days}d.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }

  return (
    <section className="card section-stack" aria-labelledby="admin-assistant-feedback-title">
      <div className="admin-feedback-head">
        <h2 id="admin-assistant-feedback-title" className="section-title">{t("feedbackTab.title", { days: DAYS[range] })}</h2>
        <div className="u-flex u-wrap u-gap-2">
          <TimeRangeTabs value={range} onChange={setRange} ranges={RANGES} />
          <button type="button" className="button-secondary" onClick={downloadCsv} disabled={!data || rows.length === 0}>{t("feedbackTab.csv")}</button>
        </div>
      </div>
      <p className="muted">{t("feedbackTab.hint")}</p>
      {failed ? (
        <div className="admin-feedback-failed">
          <StatusBanner tone="error" message={t("feedbackTab.loadFailed")} />
          <div><button type="button" className="button-secondary" onClick={() => load(range)}>{t("feedbackTab.retry")}</button></div>
        </div>
      ) : data === null ? (
        <div className="admin-feedback-skeleton" role="status" aria-label={t("feedbackTab.loading")}>
          {[0, 1, 2, 3, 4].map((key) => <span key={key} className="admin-feedback-skeleton-row" aria-hidden="true" />)}
        </div>
      ) : rows.length === 0 ? (
        <div className="admin-feedback-empty">
          <h3 className="section-title">{t("feedbackTab.emptyTitle")}</h3>
          <p className="muted">{t("feedbackTab.emptyText")}</p>
        </div>
      ) : (
        <>
          <p><strong>{t("feedbackTab.up", { count: data.up })}</strong> {t("feedbackTab.down", { count: data.down })}</p>
          <div className="admin-feedback-table">
            <DataTable
              density="compact"
              columns={[
                t("stats.feedbackPath"), t("stats.outcomes"), t("stats.feedbackStage"),
                { key: "q", label: t("stats.questions"), numeric: true }, { key: "up", label: t("stats.feedbackUp"), numeric: true },
                { key: "down", label: t("stats.feedbackDown"), numeric: true }, t("stats.feedbackReasons"),
              ]}
            >
              {rows.map((row) => (
                <tr key={`${row.path}-${row.outcome}-${row.stage}`}>
                  <td><code>{row.path}</code></td>
                  <td><Badge variant={OUTCOME_VARIANT[row.outcome] ?? "neutral"} dot>{outcomeLabel(row.outcome)}</Badge></td>
                  <td>{stageLabel(row.stage)}</td>
                  <td className="num num-end">{n(row.questions)}</td>
                  <td className="num num-end">{n(row.up)}</td>
                  <td className="num num-end">{n(row.down)}</td>
                  <td>{reasonsText(row)}</td>
                </tr>
              ))}
              <tr className="admin-feedback-total">
                <td>{t("feedbackTab.total")}</td>
                <td />
                <td />
                <td className="num num-end">{n(total.q)}</td>
                <td className="num num-end">{n(total.up)}</td>
                <td className="num num-end">{n(total.down)}</td>
                <td />
              </tr>
            </DataTable>
          </div>
          {/* Smartphone: Karten statt waagrechtes Scrollen */}
          <ul className="admin-feedback-cards">
            {rows.map((row) => (
              <li key={`${row.path}-${row.outcome}-${row.stage}`} className="admin-feedback-card">
                <div className="u-flex u-between u-gap-2 u-wrap">
                  <code>{row.path}</code>
                  <Badge variant={OUTCOME_VARIANT[row.outcome] ?? "neutral"} dot>{outcomeLabel(row.outcome)}</Badge>
                </div>
                <span className="muted num">
                  {t("feedbackTab.cardNumbers", { stage: stageLabel(row.stage), questions: row.questions, up: row.up, down: row.down })}
                </span>
                <span className="muted">{reasonsText(row)}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
