"use client";

import { useLocale, useTranslations } from "next-intl";

import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import type { AssistantTenantSettings } from "@/lib/assistant/api";
import { formatDate, formatInteger } from "@/lib/utils/format";

/**
 * Verbrauch und Rest in «Fragen» (B1), seit B2 (1.17) im Reiter Abo & Nutzung › Assistent mit
 * Zusammensetzung (Abo + Pakete). Nur Zahlen der Organisation, keine Aufschlüsselung je Person.
 */
export function TenantAssistantUsage({ settings }: { settings: AssistantTenantSettings }) {
  const t = useTranslations("assistant.settings.usage");
  const locale = useLocale();
  const n = (value: number) => formatInteger(value, locale);
  const usage = settings.usage;
  const monthLabel = (iso: string) => new Intl.DateTimeFormat(locale, { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(`${iso}T00:00:00Z`));
  const hasQuota = usage.quota !== 0;
  const empty = hasQuota && usage.remaining < settings.tariffs.S;
  // Das Kontingent beginnt jeden Kalendermonat neu: ein Rest verfällt am Monatsende
  const [year, month] = usage.month.split("-").map(Number);
  const expiresOn = new Date(Date.UTC(year, month, 0)).toISOString().slice(0, 10);
  const share = hasQuota ? (usage.used + usage.reserved) / usage.quota : 0;
  // Bei Tarif 1 zählt jede Frage einfach; sonst zeigt der Zusatz «Anzahl × wie Tarif».
  const stageHint = (count: number, tariff: number) => (tariff === 1 ? t("tariffNote", { tariff }) : t("tariffCount", { count, tariff }));

  return (
    <section className="section-stack" aria-labelledby="assistant-usage-title">
      <h2 id="assistant-usage-title" className="section-title">{t("title", { month: monthLabel(usage.month) })}</h2>
      {usage.limit_reached ? (
        <StatusBanner tone="warning" message={t("limitReached")} />
      ) : usage.quota === 0 ? (
        <StatusBanner tone="info" message={t("noQuota", { limit: settings.help_per_day })} />
      ) : empty ? (
        <StatusBanner tone="warning" message={t("empty", { limit: settings.help_per_day })} />
      ) : share >= 0.8 ? (
        <StatusBanner tone="info" message={t("nearlyEmpty", { remaining: usage.remaining, quota: usage.quota })} />
      ) : null}
      {hasQuota ? (
        <>
          <progress className="assistant-usage-meter" max={usage.quota} value={Math.min(usage.used + usage.reserved, usage.quota)} aria-label={t("meterLabel")} />
          <p className="num">{t("bar", { used: usage.used, quota: usage.quota })}</p>
        </>
      ) : null}
      <section className="assistant-usage-kpis" aria-label={t("kpiLabel")}>
        <StatTile label={t("used")} value={n(usage.used)} />
        <StatTile label={t("remaining")} value={n(usage.remaining)} />
        <StatTile label={t("expires")} value={formatDate(expiresOn)} />
        {/* Je Stufe die verbrauchten Fragen (Anzahl × Tarif); zusammen ergeben sie «Verbraucht» (Design 1.18) */}
        <StatTile label={t("help")} value={n(usage.questions.help * settings.tariffs.S)} hint={stageHint(usage.questions.help, settings.tariffs.S)} />
        <StatTile label={t("data")} value={n(usage.questions.data * settings.tariffs.M)} hint={stageHint(usage.questions.data, settings.tariffs.M)} />
        <StatTile label={t("deep")} value={n(usage.questions.deep * settings.tariffs.L)} hint={stageHint(usage.questions.deep, settings.tariffs.L)} />
      </section>
      <p className="muted">{t("tariffs", { help: settings.tariffs.S, data: settings.tariffs.M, deep: settings.tariffs.L })}</p>
      {usage.composition ? (
        <>
          <DataToolbar title={t("compositionTitle")} />
          <DataTable density="compact" columns={[t("compositionSource"), { key: "qty", label: t("compositionQuantity"), numeric: true },
            { key: "sum", label: t("compositionSum"), numeric: true }]}>
            <tr>
              <td>{t("compositionPlan")}</td>
              <td className="num num-end">–</td>
              <td className="num num-end">{n(usage.composition.plan)}</td>
            </tr>
            {usage.composition.packages.map((item) => (
              <tr key={item.code}>
                <td>{t("compositionPackage", { name: item.name, credits: item.credits })}</td>
                <td className="num num-end">{n(item.quantity)}</td>
                <td className="num num-end">{n(item.credits * item.quantity)}</td>
              </tr>
            ))}
            <tr>
              <td><strong>{t("compositionTotal")}</strong></td>
              <td className="num num-end" />
              <td className="num num-end"><strong>{n(usage.quota)}</strong></td>
            </tr>
          </DataTable>
        </>
      ) : null}
      {usage.questions.free > 0 ? <p className="muted">{t("free", { count: usage.questions.free })}</p> : null}
      <DataToolbar title={t("historyTitle")} />
      <DataTable
        density="compact"
        columns={[t("month"), { key: "used", label: t("used"), numeric: true }, { key: "questions", label: t("questions"), numeric: true }]}
      >
        {usage.history.slice().reverse().map((row) => (
          <tr key={row.month}>
            <td>{monthLabel(row.month)}</td>
            <td className="num num-end">{n(row.used)}</td>
            <td className="num num-end">{n(row.questions)}</td>
          </tr>
        ))}
      </DataTable>
      <p className="muted field-help">{t("privacy")}</p>
    </section>
  );
}
