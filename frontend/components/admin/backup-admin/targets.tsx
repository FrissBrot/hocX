"use client";

import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { HealthBadge } from "@/components/ui/health-badge";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { useVisibleInterval } from "@/lib/hooks/use-visible-interval";
import { formatTime } from "@/lib/utils/format";
import type { BackupJob, BackupProbe, BackupStatus, BackupTarget } from "@/types/api";

import { ageText, type TFunc } from "./shared";

// Backups an mehrere Orte (1.14, H-08): eine Karte je Ziel. Ziele entstehen nur auf dem Server
// (deploy.sh --add-backup-target); hier gibt es Zustand, «Backup jetzt» und «Verbindung prüfen».

const TARGET_HEALTH = { ok: "ok", warning: "warning", critical: "critical", disabled: "unknown" } as const;
const PROBE_POLL_MS = 3_000;

export function targetName(t: TFunc, target: Pick<BackupTarget, "id" | "name">): string {
  if (target.name) return target.name;
  return target.id === 1 ? t("targets.primary") : t("targets.numbered", { id: target.id });
}

export function TargetCards({ t, locale, status, isOwner, canProbe = isOwner, onChanged }: {
  /** canProbe: «Verbindung jetzt prüfen» (Recht backups.settings, 1.20) */
  t: TFunc; locale: string; status: BackupStatus; isOwner: boolean; canProbe?: boolean; onChanged: () => Promise<void>;
}) {
  const showToast = useToast();
  const [busy, setBusy] = useState<string | null>(null);
  const [now] = useState(() => Date.now());
  const targets = status.targets ?? [];
  const probing = targets.some((target) => target.probe.state === "pending");
  // Laufende Verbindungsprüfung: Ergebnis nachladen, bis der Worker es geschrieben hat
  useVisibleInterval(() => void onChanged(), probing ? PROBE_POLL_MS : null);
  if (targets.length === 0) return null;

  async function run(target: BackupTarget, action: "backup" | "probe") {
    setBusy(`${action}-${target.id}`);
    try {
      if (action === "backup") {
        await browserApiFetch<BackupJob>("/api/admin/backups", {
          method: "POST", body: JSON.stringify({ target_id: target.id, idempotency_key: `backup-t${target.id}-${Date.now()}` }),
        });
        showToast(t("targets.backupQueued", { name: targetName(t, target) }), "success");
      } else {
        await stepUpFetch<BackupProbe>("backup-settings", `/api/admin/backups/probe?target_id=${target.id}`, { method: "POST" });
        showToast(t("probe.requested"), "info");
      }
      await onChanged();
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("toast.failed"), "error");
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="backup-targets-section" aria-labelledby="backup-targets-title">
      <div className="backup-section-head">
        <h2 id="backup-targets-title" className="backup-section-title">{t("targets.title")}</h2>
        <p className="muted">{t("targets.description")}</p>
      </div>
      <ul className="backup-targets">
        {targets.map((target) => {
          const problem = target.problems[0];
          const disabled = busy !== null || !status.enabled || !target.configured;
          return (
            <li key={target.id} className="card backup-target-card">
              <div className="backup-target-head">
                <strong className="backup-target-name">{targetName(t, target)}</strong>
                <HealthBadge state={TARGET_HEALTH[target.overall]} label={target.configured ? t(`targets.state.${target.overall}`) : t("targets.removed")} />
              </div>
              <div className="backup-badges">
                {target.id === 1 ? <Badge variant="neutral">{t("targets.primaryBadge")}</Badge> : null}
                {target.immutable ? <Badge variant="info">{t("targets.immutable")}</Badge> : null}
              </div>
              <dl className="backup-target-facts">
                <dt>{t("targets.lastSuccess")}</dt>
                <dd>{target.last_success_at ? ageText(t, target.last_success_at, now) : t("overview.never")}</dd>
                <dt>{t("overview.nextBackup")}</dt>
                <dd className="num">{target.next_backup_at ? formatTime(target.next_backup_at, locale) : "—"}</dd>
                <dt>{t("hero.points")}</dt>
                <dd className="num">{target.restore_point_count.toLocaleString(locale)}</dd>
                <dt>{t("targets.schedule")}</dt>
                <dd>{t("levels.intervalHours", { hours: target.interval_hours })}</dd>
                {target.repository_url ? (<><dt>{t("targets.address")}</dt><dd className="backup-mono-ellipsis">{target.repository_url}</dd></>) : null}
              </dl>
              {problem ? (
                <p className="backup-target-problem">
                  <Badge variant={problem.severity === "critical" ? "danger" : "warning"}>{t(`severity.${problem.severity}`)}</Badge>{" "}
                  {t.has(`problemTitle.${problem.code}`) ? t(`problemTitle.${problem.code}`) : problem.code}
                </p>
              ) : null}
              {target.probe.state === "pending" ? <p className="muted backup-small" aria-live="polite">{t("probe.running")}</p> : null}
              {target.probe.state === "done" ? (
                <p className="muted backup-small" aria-live="polite">{target.probe.ok ? t("targets.probeOk") : t("targets.probeFailed")}</p>
              ) : null}
              {isOwner && target.configured ? (
                <div className="table-actions backup-target-actions">
                  {canProbe ? <button type="button" className="button-secondary" disabled={disabled || target.probe.state === "pending"}
                    onClick={() => void run(target, "probe")}>{t("probe.run")}</button> : null}
                  <button type="button" className="button-secondary" disabled={disabled}
                    onClick={() => void run(target, "backup")}>{t("targets.backupNow")}</button>
                </div>
              ) : null}
            </li>
          );
        })}
      </ul>
      <p className="muted backup-small">{t("targets.setupHint")}</p>
    </section>
  );
}
