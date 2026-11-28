"use client";

import { useState } from "react";

import { DateInput } from "@/components/ui/date-input";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate } from "@/lib/utils/format";
import type { BackupSet } from "@/types/api";

import { isoDay, PROTECT_MAX_DAYS } from "./backup-utils";
import type { TFunc } from "./shared";

/** Schutz eines Sicherungspunkts vor der Aufbewahrung: läuft immer ab (Datenschutz-Audit DEL-02).
 * Owner setzen oder verlängern ihn mit einem Pflichtdatum und heben ihn wieder auf; alle anderen
 * sehen nur den Stand. Steht in der Detail-Schublade - bewusst kein weiteres Modal. */
export function ProtectionPanel({ t, set, isOwner, onChanged }: {
  t: TFunc; set: BackupSet; isOwner: boolean; onChanged: (set: BackupSet) => void;
}) {
  const confirm = useConfirm();
  const showToast = useToast();
  const current = set.protected && set.protected_until ? set.protected_until.slice(0, 10) : "";
  const [until, setUntil] = useState(current);
  const [busy, setBusy] = useState(false);
  const today = isoDay(new Date());
  const latest = isoDay(new Date(Date.now() + PROTECT_MAX_DAYS * 86_400_000));
  const valid = until !== "" && until >= today && until <= latest; // i18n-ok: Datumsvergleich, kein UI-Text
  const available = set.state === "completed" || set.state === "partial";

  async function save(body: { protected: boolean; protected_until: string | null }, done: string) {
    setBusy(true);
    try {
      const updated = await browserApiFetch<BackupSet>(`/api/admin/backups/sets/${encodeURIComponent(set.id)}/protection`,
        { method: "PUT", body: JSON.stringify(body) });
      setUntil(updated.protected && updated.protected_until ? updated.protected_until.slice(0, 10) : "");
      onChanged(updated);
      showToast(done, "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("toast.failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function lift() {
    if (!(await confirm({ message: t("protection.confirmLift"), confirmLabel: t("protection.lift") }))) return;
    await save({ protected: false, protected_until: null }, t("protection.lifted"));
  }

  return (
    <div className="backup-stack">
      <h3 className="backup-subtitle">{t("protection.title")}</h3>
      <p className="muted backup-small">
        {set.protected && set.protected_until ? t("protection.activeUntil", { date: formatDate(set.protected_until) }) : t("protection.inactive")}
        {set.protected && set.protected_reason ? ` · ${set.protected_reason}` : ""}
      </p>
      {isOwner && available ? (
        <div className="backup-protection-form">
          <label className="field-stack">
            <span className="field-label">{t("protection.until")}</span>
            <DateInput value={until} onChange={setUntil} min={today} max={latest} disabled={busy} />
            <span className="field-help">{t("protection.hint")}</span>
          </label>
          <div className="backup-protection-actions">
            <button type="button" className="button-secondary" disabled={busy || !valid || until === current}
              onClick={() => void save({ protected: true, protected_until: until }, t("protection.saved", { date: formatDate(until) }))}>
              {set.protected ? t("protection.change") : t("protection.protect")}
            </button>
            {set.protected ? <button type="button" className="button-ghost" disabled={busy} onClick={() => void lift()}>{t("protection.lift")}</button> : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
