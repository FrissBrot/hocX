"use client";

import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { parseFeeRappen, parseThresholdRappen } from "@/lib/finances/reminder-fees";
import { firstNonAscendingStage, parseStageDays, stageBadgeVariant, stageKind } from "@/lib/finances/reminder-stages";
import type { BankSettings } from "@/types/api";

type TFunc = (key: string, values?: Record<string, string | number>) => string;

const DEFAULT_DAYS = [10, 30, 60];

/**
 * Einstellungen «Bankabgleich und Erinnerungen» (1.19 Design Nr. 113): Abschnitt «Zahlungen» (Auto-Buchung,
 * Überzahlungs-Schwelle) und «Erinnerungen» mit je einer Karte pro Stufe in Reihenfolge (Tage nach Fälligkeit und
 * Gebühr der Stufe nebeneinander, Produktentscheid 30.12.). Die Tage werden nie still umsortiert: nicht aufsteigende
 * Tage zeigen einen Hinweis an der Stufe und sperren «Speichern» - sonst landete eine Gebühr bei der falschen Stufe.
 * Scheitert das Speichern, bleibt der Dialog mit allen Eingaben offen.
 */
export function BankSettingsModal({ open, settings, canWrite, t, onClose, onSave }: {
  open: boolean;
  settings: BankSettings;
  canWrite: boolean;
  t: TFunc;
  onClose: () => void;
  /** true = gespeichert (Dialog schliesst), false = fehlgeschlagen (Eingaben bleiben) */
  onSave: (next: BankSettings) => Promise<boolean>;
}) {
  const [draft, setDraft] = useState<BankSettings>(settings);
  // 1.19 M-a (Entscheid M1): 1 bis 3 Stufen je Buch; die Tage gelten ab Fälligkeit, jede Stufe wartet zudem die Frist ab
  const [stages, setStages] = useState(Math.min(3, Math.max(1, draft.reminder_after_days.length)));
  // Tage als Text erfassen (sonst wird «45» beim Tippen über «4» zur Fehlermeldung bzw. zu 1)
  const [dayTexts, setDayTexts] = useState<string[]>(
    [0, 1, 2].map((i) => String(draft.reminder_after_days[i] ?? DEFAULT_DAYS[i]))
  );
  // Frist als Text erfassen und erst beim Verlassen/Speichern begrenzen (sonst wird «15» beim Tippen zu 5)
  const [deadlineText, setDeadlineText] = useState(String(draft.reminder_deadline_days ?? 10));
  const clampDeadline = (value: string) => Math.max(5, Math.min(60, Number(value) || 10));
  // 1.19 M2 (Entscheid M2 B): optionale Gebühr je Stufe in CHF, leer/0 = keine Gebühr (Standard)
  const [feeTexts, setFeeTexts] = useState<string[]>(
    [0, 1, 2].map((i) => { const rp = draft.reminder_fees_rappen?.[i] ?? 0; return rp ? (rp / 100).toFixed(2) : ""; })
  );
  // 1.19 Ü4: Schwelle für kleine Überzahlungen (CHF, leer/0 = aus)
  const [thresholdText, setThresholdText] = useState(
    draft.overpayment_threshold_rappen ? (draft.overpayment_threshold_rappen / 100).toFixed(2) : ""
  );
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);

  const days = Array.from({ length: stages }, (_, i) => parseStageDays(dayTexts[i] ?? ""));
  const dayInvalid = (i: number) => days[i] === null;
  const notAscendingAt = days.every((d) => d !== null) ? firstNonAscendingStage(days as number[]) : -1;
  const feeInvalid = (i: number) => parseFeeRappen(feeTexts[i] ?? "") === null;
  const thresholdInvalid = parseThresholdRappen(thresholdText) === null;
  // Ungültiges nicht still zu 0 machen oder umsortieren: Speichern bleibt gesperrt, bis alle Felder stimmen
  const settingsInvalid = days.some((d) => d === null) || notAscendingAt >= 0
    || Array.from({ length: stages }, (_, i) => feeInvalid(i)).some(Boolean) || thresholdInvalid;
  const kindOf = (i: number) => stageKind(i + 1, stages);
  const stageName = (i: number) => t(`bank.stageKind.${kindOf(i)}`);

  async function submit() {
    if (settingsInvalid) return;
    const fees = Array.from({ length: stages }, (_, i) => parseFeeRappen(feeTexts[i] ?? "") ?? 0);
    setSaving(true);
    setFailed(false);
    const ok = await onSave({ ...draft, reminder_after_days: days as number[], reminder_deadline_days: clampDeadline(deadlineText),
      reminder_fees_rappen: fees, overpayment_threshold_rappen: parseThresholdRappen(thresholdText) ?? 0 });
    setSaving(false);
    if (ok) onClose();
    else setFailed(true);
  }

  function formatMoneyText(text: string, parse: (value: string) => number | null): string {
    const rp = parse(text);
    if (rp === null) return text;
    return rp === 0 ? "" : (rp / 100).toFixed(2);
  }

  return (
    <Modal open={open} title={t("bank.settingsTitle")} description={t("bank.settingsLead")} size="m" onClose={onClose}
      footer={canWrite ? (
        <>
          <button type="button" className="button-ghost" onClick={onClose}>{t("bank.cancel")}</button>
          <button type="button" className="button-primary" onClick={() => void submit()} disabled={settingsInvalid || saving}>{t("bank.save")}</button>
        </>
      ) : undefined}>
      <div className="bank-settings">
        {failed ? (
          <StatusBanner tone="error" title={t("bank.settingsFailedTitle")} message={t("bank.settingsFailedHint")}
            actions={<button type="button" className="button-secondary" disabled={saving} onClick={() => void submit()}>{t("bank.retry")}</button>} />
        ) : null}
        <section className="bank-settings-section" aria-labelledby="bank-settings-payments">
          <h3 id="bank-settings-payments" className="bank-settings-title">{t("bank.sectionPayments")}</h3>
          <Switch
            checked={draft.bank_match_mode === "auto"}
            onChange={(checked) => setDraft({ ...draft, bank_match_mode: checked ? "auto" : "suggest" })}
            disabled={!canWrite}
            searchAnchor="bank-auto-match"
            label={t("bank.autoMatchLabel")}
            help={t("bank.autoMatchShort")}
          />
          <label className="field-stack">
            <span className="field-label">{t("bank.overpaymentThresholdShort")}</span>
            <input inputMode="decimal" className="num" value={thresholdText} placeholder={t("bank.feeNone")} disabled={!canWrite}
              aria-invalid={thresholdInvalid || undefined}
              onChange={(e) => setThresholdText(e.target.value)}
              onBlur={() => setThresholdText(formatMoneyText(thresholdText, parseThresholdRappen))} />
            <span className="field-help">{t("bank.overpaymentThresholdShortHelp")}</span>
          </label>
        </section>

        <section className="bank-settings-section" aria-labelledby="bank-settings-reminders">
          <h3 id="bank-settings-reminders" className="bank-settings-title">{t("bank.sectionReminders")}</h3>
          <Switch
            checked={draft.reminder_mode === "auto"}
            onChange={(checked) => setDraft({ ...draft, reminder_mode: checked ? "auto" : "suggest" })}
            disabled={!canWrite}
            searchAnchor="bank-reminders"
            label={t("bank.autoReminderLabel")}
            help={t("bank.autoReminderShort")}
          />
          <label className="field-stack bank-stage-count">
            <span className="field-label">{t("bank.stageCount")}</span>
            <Select value={String(stages)} onChange={(e) => setStages(Number(e.target.value))} disabled={!canWrite}>
              {[1, 2, 3].map((n) => <option key={n} value={String(n)}>{t("bank.stageCountOption", { count: n })}</option>)}
            </Select>
          </label>
          <ol className="bank-stage-cards" aria-label={t("bank.stagesAria")}>
            {Array.from({ length: stages }, (_, i) => {
              const errorId = `bank-stage-${i}-error`;
              const showOrderError = notAscendingAt === i;
              return (
                <li key={i} className="card bank-stage-card" aria-label={stageName(i)}>
                  <Badge variant={stageBadgeVariant(kindOf(i))}>{stageName(i)}</Badge>
                  <label className="field-stack">
                    <span className="field-label">{t("bank.stageDaysShort")}</span>
                    <input inputMode="numeric" className="num" value={dayTexts[i] ?? ""} disabled={!canWrite}
                      aria-label={t("bank.stageDaysAria", { kind: stageName(i) })}
                      aria-invalid={dayInvalid(i) || showOrderError || undefined}
                      aria-describedby={showOrderError || dayInvalid(i) ? errorId : undefined}
                      onChange={(e) => setDayTexts(dayTexts.map((v, k) => (k === i ? e.target.value : v)))} />
                    {showOrderError ? (
                      <span id={errorId} className="field-error">
                        {t("bank.stageDaysNotAscending", { previous: stageName(i - 1), days: days[i - 1] ?? 0 })}
                      </span>
                    ) : dayInvalid(i) ? (
                      <span id={errorId} className="field-error">{t("bank.stageDaysInvalid")}</span>
                    ) : null}
                  </label>
                  <label className="field-stack">
                    <span className="field-label">{t("bank.stageFeeShort")}</span>
                    <input inputMode="decimal" className="num" value={feeTexts[i] ?? ""} placeholder={t("bank.feeNone")} disabled={!canWrite}
                      aria-label={t("bank.stageFeeAria", { kind: stageName(i) })}
                      aria-invalid={feeInvalid(i) || undefined}
                      onChange={(e) => setFeeTexts(feeTexts.map((v, k) => (k === i ? e.target.value : v)))}
                      onBlur={() => setFeeTexts(feeTexts.map((v, k) => (k === i ? formatMoneyText(v, parseFeeRappen) : v)))} />
                  </label>
                </li>
              );
            })}
          </ol>
          <label className="field-stack bank-stage-count">
            <span className="field-label">{t("bank.deadlineDays")}</span>
            <input inputMode="numeric" className="num" value={deadlineText} disabled={!canWrite}
              onChange={(e) => setDeadlineText(e.target.value)}
              onBlur={() => setDeadlineText(String(clampDeadline(deadlineText)))} />
          </label>
          <p className="field-help">{t("bank.deadlineNote", { days: clampDeadline(deadlineText) })}</p>
          <p className="field-help">{t("bank.feesNoteShort")}</p>
        </section>
      </div>
    </Modal>
  );
}
