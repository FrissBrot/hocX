"use client";

import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ClassificationBadge } from "@/components/ui/classification-badge";
import { Modal } from "@/components/ui/modal";
import { useReasonDialog } from "@/components/ui/reason-dialog";
import { Select } from "@/components/ui/select";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import type { ProtocolClassification as ClassificationInfo } from "@/types/api";

// Stufen, die am Protokoll wählbar sind (1 intern, 2 vertraulich); «öffentlich» folgt mit «veröffentlichen»
const SELECTABLE = [1, 2] as const;
const CONFIDENTIAL = 2;

type Props = {
  protocolId: string;
  /** Wirksame Stufe aus dem Protokoll (Maximum aus gewählter Stufe und Mindeststufe) */
  initialLevel: number;
  /** Bearbeitende (meetings.edit) im offenen Protokoll; sonst nur Anzeige */
  editable: boolean;
};

/**
 * Klassifizierung eines Protokolls im Kopf des Editors (1.15, K3): Badge mit der wirksamen Stufe.
 * Ein Klick öffnet die Details (Mindeststufe aus dem Inhalt, Gründe, Ausnahme) und - für
 * Bearbeitende - die Wahl der Stufe. Herabstufen verlangt eine Begründung und die Bestätigung mit
 * dem zweiten Faktor (Step-up-Dialog des API-Clients).
 */
export function ProtocolClassification({ protocolId, initialLevel, editable }: Props) {
  const t = useTranslations("protocols.classification");
  const tLevel = useTranslations("common.classification");
  const showToast = useToast();
  const { requestReason, dialog: reasonDialog } = useReasonDialog();
  const [level, setLevel] = useState(initialLevel);
  const [open, setOpen] = useState(false);
  const [info, setInfo] = useState<ClassificationInfo | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoadFailed(false);
    try {
      const loaded = await browserApiFetch<ClassificationInfo>(`/api/protocols/${protocolId}/classification`);
      setInfo(loaded);
      setLevel(loaded.level);
    } catch {
      setLoadFailed(true);
    }
  }, [protocolId]);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  // Neuer Stand vom Server (z. B. nach dem Abschliessen: Mindeststufe aus dem Inhalt)
  useEffect(() => {
    setLevel(initialLevel);
  }, [initialLevel]);

  async function change(next: number) {
    if (!info || next === info.classification) return;
    let reason: string | null = null;
    if (next < info.classification) {
      reason = await requestReason({
        title: t("lowerTitle"),
        description: t("lowerDescription"),
        confirmLabel: t("lowerConfirm"),
        tone: "danger",
      });
      if (reason === null) return;
    }
    setSaving(true);
    try {
      const saved = await browserApiFetch<ClassificationInfo>(`/api/protocols/${protocolId}/classification`, {
        method: "PUT",
        body: JSON.stringify({ classification: next, reason }),
        stepUpDescription: t("stepUpDescription"),
      });
      setInfo(saved);
      setLevel(saved.level);
      showToast(t("saved"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("saveFailed")), "error");
    } finally {
      setSaving(false);
    }
  }

  const reasons = info?.reasons.map((reason) => t(`reason.${reason}`)).join(", ") ?? "";
  const finalBelowContent = info !== null && info.final && info.reasons.length !== 0 && !(info.level >= CONFIDENTIAL);
  const canChoose = editable && info !== null && !info.final && (info.can_raise || info.can_lower);

  return (
    <>
      <button
        type="button"
        className="classification-trigger"
        onClick={() => setOpen(true)}
        aria-label={t("open", { level: tLevel(levelKey(level)) })}
      >
        <ClassificationBadge level={level} />
      </button>
      <Modal open={open} onClose={() => setOpen(false)} title={t("modalTitle")}>
        <div className="grid">
          {loadFailed ? <p className="field-help">{t("loadFailed")}</p> : null}
          {info === null && !loadFailed ? <p className="field-help">{t("loading")}</p> : null}
          {info !== null ? (
            <>
              <p className="classification-current">
                <ClassificationBadge level={info.level} />
                <span>{t(`levelHelp.${levelKey(info.level)}`)}</span>
              </p>
              {info.reasons.length > 0 && info.projected_minimum !== null && !info.final ? (
                <p className="field-help">
                  {info.exception_active
                    ? t("exceptionActive", { reasons })
                    : t("projectedMinimum", { reasons, level: tLevel(levelKey(info.projected_minimum)) })}
                </p>
              ) : null}
              {finalBelowContent ? (
                <p className="field-help">{info.exception_active ? t("exceptionActive", { reasons }) : t("legacyHint", { reasons })}</p>
              ) : null}
              {info.classification_min > 1 ? <p className="field-help">{t("minimumHint", { level: tLevel(levelKey(info.classification_min)) })}</p> : null}
              {canChoose ? (
                <label className="field-stack">
                  <span className="field-label">{t("label")}</span>
                  <Select value={String(info.classification)} disabled={saving} onChange={(event) => void change(Number(event.target.value))}>
                    {SELECTABLE.map((value) => (
                      <option key={value} value={String(value)}>{tLevel(levelKey(value))}</option>
                    ))}
                  </Select>
                  <span className="field-help">{t("chooseHelp")}</span>
                </label>
              ) : null}
              {editable && info.final ? <p className="field-help">{t("finalHint")}</p> : null}
            </>
          ) : null}
        </div>
      </Modal>
      {reasonDialog}
    </>
  );
}

function levelKey(level: number): "public" | "internal" | "confidential" | "strictly_confidential" {
  if (level <= 0) return "public";
  if (level === 1) return "internal";
  if (level === 2) return "confidential";
  return "strictly_confidential";
}
