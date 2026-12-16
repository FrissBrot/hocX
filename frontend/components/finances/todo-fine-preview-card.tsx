"use client";

import "@/app/styles/todo-fine.css";

import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { formatDate, formatMoney, formatShortWeekdayDate, formatWeekdayDate } from "@/lib/utils/format";
import type { TodoFinePreview } from "@/types/api";

/**
 * Bussen-Vorschau im Pendenz-Dialog (Design «hocX Pendenz Busse Vorschau», 1.11): Zustand,
 * Betrag mit Datum, Stufen als Liste und ein Satz, wie es weitergeht. Alle Zahlen kommen aus
 * `fine_preview` des Backends (dieselbe Rechnung wie beim Einfrieren), hier wird nichts gerechnet.
 */
export function TodoFinePreviewCard({ preview, currency }: { preview: TodoFinePreview; currency: string }) {
  const t = useTranslations("finances");
  const locale = useLocale();
  const money = (value: number) => formatMoney(Number(value), currency, locale, { currencyFirst: true });
  const plain = (value: number) => formatMoney(Number(value), "", locale);
  const p = "todoFines.todo.preview";

  const stateLabel = preview.state === "upcoming" ? t(`${p}.state.upcoming`)
    : preview.state === "running" ? t(`${p}.state.running`, { count: preview.days_late })
    : t(`${p}.state.frozen`);
  const badge = preview.state === "upcoming" ? "neutral" : preview.state === "running" ? "warning" : "info";
  const headLabel = preview.state === "upcoming" ? t(`${p}.firstFine`, { date: formatWeekdayDate(preview.day, locale) })
    : preview.state === "running" ? t(`${p}.today`, { date: formatShortWeekdayDate(preview.day, locale) })
    : t(`${p}.doneLate`, { date: formatDate(preview.day), count: preview.days_late });

  const tariff = preview.tariff_name ?? (preview.kind === "fixed" ? t("todoFines.todo.v2.fixed") : t("todoFines.todo.v2.defaultTariff"));
  const who = preview.participant_name
    ? t(`${p}.personTariff`, { name: preview.participant_name, tariff })
    : t(`${p}.people`, { count: preview.people });
  const sub = preview.state === "upcoming" ? t(`${p}.ifStillOpen`, { who }) : who;

  const rate = preview.rate;
  const rateText = rate
    ? Number(rate.interval_amount) > 0
      ? Number(rate.base_amount) > 0
        ? t(`${p}.rateBoth`, { base: money(rate.base_amount), amount: plain(rate.interval_amount), days: rate.interval_days })
        : t(`${p}.ratePer`, { amount: money(rate.interval_amount), days: rate.interval_days })
      : t(`${p}.rateOnce`, { base: money(rate.base_amount) })
    : null;
  const rises = preview.kind === "rule" && (rate ? Number(rate.interval_amount) > 0 : preview.steps.length > 1);
  const foot = preview.state === "frozen" ? t(`${p}.footFrozen`)
    : preview.state === "running" ? t(`${p}.footRunning`)
    : rises ? t(`${p}.footRises`)
    : preview.kind === "fixed" ? t(`${p}.footFixed`)
    : t(`${p}.footFlat`);

  return (
    <section className="todo-fine-preview" aria-label={t(`${p}.title`)}>
      <div className="todo-fine-preview-head">
        <Badge variant={badge}>{stateLabel}</Badge>
      </div>
      <div className="todo-fine-preview-main">
        <span className="todo-fine-preview-label">{headLabel}</span>
        <strong className="todo-fine-preview-amount num">{money(preview.amount)}</strong>
        <span className="todo-fine-preview-label">{sub}</span>
      </div>
      {preview.state !== "frozen" && preview.steps.length > 0 ? (
        <ol className="todo-fine-preview-steps" aria-label={t(`${p}.stepsLabel`)}>
          {preview.steps.map((step) => (
            <li
              key={step.days_late}
              className={`todo-fine-preview-step${step.past ? " todo-fine-preview-step-past" : ""}${step.next ? " todo-fine-preview-step-next" : ""}`}
              aria-current={step.next ? "step" : undefined}
            >
              <span className="todo-fine-preview-dot" aria-hidden="true" />
              <span className="todo-fine-preview-date">
                {formatShortWeekdayDate(step.day, locale)}
                <span className="todo-fine-preview-late"> · {step.next ? t(`${p}.next`) : t(`${p}.days`, { count: step.days_late })}</span>
                {step.past ? <span className="visually-hidden"> · {t(`${p}.reached`)}</span> : null}
                {step.next ? <span className="visually-hidden"> · {t(`${p}.days`, { count: step.days_late })}</span> : null}
              </span>
              <strong>{money(step.amount)}</strong>
            </li>
          ))}
        </ol>
      ) : null}
      <div className="todo-fine-preview-foot">
        {rateText && preview.state !== "frozen" ? `${rateText} ` : null}
        {foot}
      </div>
    </section>
  );
}
