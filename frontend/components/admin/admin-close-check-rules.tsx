"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ActionMenu } from "@/components/ui/action-menu";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { formatDateTime, formatInteger } from "@/lib/utils/format";

// Plattform-Konsole › Assistent › «Prüfregeln» (hocX 1.18, Design Nr. 25): Regeln des Abschluss-Checks mit
// Modus (aktiv, leise, Schatten, aus) und Zählern der letzten 30 Tage. Nur Zahlen, nie Inhalt oder
// Organisation. Modus ändern verlangt eine frische Bestätigung (Step-up «platform-settings»), Owner.

type Mode = "active" | "quiet" | "shadow" | "off";
type Rule = {
  rule: string;
  group: "data" | "text";
  level: "notice" | "hint";
  default_mode: Mode;
  mode: Mode;
  mode_reason: "default" | "auto" | "console";
  source: string;
  changed_at: string | null;
  review_cases: number | null;
  review_ignored: number | null;
  last_30_days: { shown: number; accepted: number; ignored: number; shadow: number };
};
type Payload = { rules: Rule[] };

const API = "/api/admin/assistant/close-check";
const MODES: Mode[] = ["active", "quiet", "shadow", "off"];
const MODE_VARIANT: Record<Mode, BadgeVariant> = { active: "success", quiet: "warning", shadow: "neutral", off: "neutral" };

export function AdminCloseCheckRules() {
  const t = useTranslations("admin.assistant.closeCheck");
  const tRule = useTranslations("protocols.editor.closeCheck.rule");
  const locale = useLocale();
  const showToast = useToast();
  const [rules, setRules] = useState<Rule[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<Payload>(API)
      .then((data) => { if (!cancelled) setRules(data.rules); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, []);

  async function setMode(rule: string, mode: Mode) {
    setBusy(rule);
    try {
      const body = JSON.stringify({ mode });
      const data = await stepUpFetch<Payload>("platform-settings", `${API}/${rule}`, { method: "PUT", body });
      setRules(data.rules);
      showToast(t("saved"), "success");
    } catch (error) {
      showToast(error instanceof ApiError && error.message ? error.message : t("saveFailed"), "error");
    } finally {
      setBusy(null);
    }
  }

  // Nenner = angezeigt; Schattenregeln zeigen nichts an, darum «–» statt 0 %
  const percent = (part: number, shown: number, mode: Mode) => (mode === "shadow" || shown === 0 ? "–" : `${Math.round((part / shown) * 100)} %`);
  const ruleName = (code: string) => (tRule.has(code) ? tRule(code) : code);
  const hasNumbers = (rules ?? []).some((row) => row.last_30_days.shown + row.last_30_days.shadow > 0);

  return (
    <div className="grid" aria-busy={rules === null && !failed}>
      <section className="card grid">
        <h2 className="section-title">{t("title")}</h2>
        <p className="muted">{t("intro")}</p>
        <StatusBanner tone="info" message={t("explain")} />
        {failed ? <StatusBanner tone="error" message={t("loadFailed")} /> : null}
        {rules && !hasNumbers ? <StatusBanner tone="neutral" message={t("emptyText")} /> : null}
        <DataTable
          density="compact"
          columns={[
            t("col.rule"), t("col.source"),
            { key: "shown", label: t("col.shown"), numeric: true },
            { key: "accepted", label: t("col.accepted"), numeric: true },
            { key: "ignored", label: t("col.ignored"), numeric: true },
            t("col.mode"), t("col.reason"), "",
          ]}
          emptyMessage={rules === null ? t("loading") : t("none")}
        >
          {(rules ?? []).map((row) => {
            const { shown, accepted, ignored } = row.last_30_days;
            return (
              <tr key={row.rule}>
                <td>{ruleName(row.rule)}</td>
                <td>{t(`source.${row.source}`)}</td>
                <td className="num num-end">{row.mode === "shadow" ? "–" : formatInteger(shown, locale)}</td>
                <td className="num num-end">{percent(accepted, shown, row.mode)}</td>
                <td className="num num-end">{percent(ignored, shown, row.mode)}</td>
                <td><Badge variant={MODE_VARIANT[row.mode]}>{t(`mode.${row.mode}`)}</Badge></td>
                <td>
                  {t(`reason.${row.mode_reason}`)}
                  {row.mode_reason === "auto" && row.changed_at ? <small className="muted"> · {formatDateTime(row.changed_at, locale)}</small> : null}
                </td>
                <td>
                  <ActionMenu
                    ariaLabel={t("modeMenu", { rule: ruleName(row.rule) })}
                    items={MODES.filter((mode) => mode !== row.mode).map((mode) => ({ label: t(`setMode.${mode}`), onClick: () => void setMode(row.rule, mode), disabled: busy === row.rule }))}
                  />
                </td>
              </tr>
            );
          })}
        </DataTable>
      </section>
    </div>
  );
}
