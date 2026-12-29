"use client";

import { useState } from "react";

import { DateInput } from "@/components/ui/date-input";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { appCalendarDate, formatDate } from "@/lib/utils/format";
import type { BackupSet } from "@/types/api";

import { isoDay, PROTECT_MAX_DAYS } from "./backup-utils";
import type { TFunc } from "./shared";

/** Schutz eines Sicherungspunkts vor der Aufbewahrung: läuft immer ab (Datenschutz-Audit DEL-02).
 * Owner setzen oder verlängern ihn mit einem Pflichtdatum; verkürzen und aufheben nur nach Rückfrage
 * und mit Passkey-Bestätigung (wie das Ändern der Aufbewahrungsregeln). Alle anderen
 * sehen nur den Stand. Steht in der Detail-Schublade - bewusst kein weiteres Modal. */
export function ProtectionPanel({ t, set, isOwner, canReduce = isOwner, onChanged }: {
  /** canReduce: Aufheben/Verkürzen (Recht backups.settings, 1.20); Schützen/Verlängern mit isOwner (backups.manage) */
  t: TFunc; set: BackupSet; isOwner: boolean; canReduce?: boolean; onChanged: (set: BackupSet) => void;
}) {
  const confirm = useConfirm();
  const showToast = useToast();
  // Die Frist ist ein Zeitpunkt in UTC (Standard: Sicherung + n Tage, von Hand: 23:59:59 Schweizer
  // Zeit). Ihr Kalendertag ist der Schweizer Tag - der UTC-Tag wäre nach Mitternacht der Vortag.
  const current = set.protected && set.protected_until ? appCalendarDate(set.protected_until) : "";
  const [until, setUntil] = useState(current);
  const [busy, setBusy] = useState(false);
  const today = isoDay(new Date());
  const latest = isoDay(new Date(Date.now() + PROTECT_MAX_DAYS * 86_400_000));
  const valid = until !== "" && until >= today && until <= latest; // i18n-ok: Datumsvergleich, kein UI-Text
  const available = set.state === "completed" || set.state === "partial";

  // Aufheben und Verkürzen schwächen den Schutz (die Retention kann den Punkt früher entfernen):
  // eigene Route mit frischer Passkey-Bestätigung. Schützen und Verlängern gehen ohne.
  const shortens = set.protected && current !== "" && until !== "" && until < current; // i18n-ok: Datumsvergleich, kein UI-Text

  async function save(body: { protected: boolean; protected_until: string | null }, done: string, reduce: boolean) {
    setBusy(true);
    try {
      const path = `/api/admin/backups/sets/${encodeURIComponent(set.id)}/protection`;
      const init = { method: "PUT", body: JSON.stringify(body) };
      const updated = reduce
        ? await stepUpFetch<BackupSet>("backup-settings", `${path}/reduce`, init)
        : await browserApiFetch<BackupSet>(path, init);
      setUntil(updated.protected && updated.protected_until ? appCalendarDate(updated.protected_until) : "");
      onChanged(updated);
      showToast(done, "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("toast.failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function protect() {
    if (shortens && !(await confirm({ message: t("protection.confirmShorten", { date: formatDate(until) }), confirmLabel: t("protection.shortenWithPasskey") }))) return;
    await save({ protected: true, protected_until: until }, t("protection.saved", { date: formatDate(until) }), shortens);
  }

  async function lift() {
    if (!(await confirm({ message: t("protection.confirmLift"), confirmLabel: t("protection.liftWithPasskey") }))) return;
    await save({ protected: false, protected_until: null }, t("protection.lifted"), true);
  }

  return (
    <div className="backup-stack">
      <h3 className="backup-subtitle">{t("protection.title")}</h3>
      <p className="muted backup-small">
        {set.protected && set.protected_until ? t("protection.activeUntil", { date: formatDate(current) }) : t("protection.inactive")}
        {set.protected && set.protected_reason ? ` · ${set.protected_reason}` : ""}
      </p>
      {isOwner && available ? (
        <div className="backup-protection-form">
          <label className="field-stack">
            <span className="field-label">{t("protection.until")}</span>
            <DateInput value={until} onChange={setUntil} min={today} max={latest} disabled={busy} />
            <span className="field-help">{t("protection.hint")} {t("protection.passkeyHint")}</span>
          </label>
          <div className="backup-protection-actions">
            <button type="button" className="button-secondary" disabled={busy || !valid || until === current || (shortens && !canReduce)}
              onClick={() => void protect()}>
              {!set.protected ? t("protection.protect") : shortens ? t("protection.shortenWithPasskey") : t("protection.change")}
            </button>
            {set.protected && canReduce ? <button type="button" className="button-ghost" disabled={busy} onClick={() => void lift()}>{t("protection.lift")}</button> : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
