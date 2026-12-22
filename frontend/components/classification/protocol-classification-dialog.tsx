"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ClassificationDialog } from "@/components/classification/classification-dialog";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import type { ProtocolClassification as ClassificationInfo } from "@/types/api";

// «Stufe ändern» des Protokolls: seit 1.19 der gemeinsame Dialog (Design Nr. 102, Auswahlkarten; Senken
// mit Begründung und zweitem Faktor im selben Dialog). Hier nur der Stand des Protokolls (Mindeststufe aus
// dem Inhalt, Gründe, Ausnahme) und das Speichern. Nachgeladen aus protocol-classification.tsx beim ersten
// Öffnen (Budget der Protokollseite).

const CONFIDENTIAL = 2;

type Props = {
  protocolId: string;
  editable: boolean;
  onClose: () => void;
  /** Neue wirksame Stufe nach dem Speichern (Badge im Kopf) */
  onLevel: (level: number) => void;
};

export function levelKey(level: number): "public" | "internal" | "confidential" | "strictly_confidential" {
  if (level <= 0) return "public";
  if (level === 1) return "internal";
  if (level === 2) return "confidential";
  return "strictly_confidential";
}

export function ProtocolClassificationDialog({ protocolId, editable, onClose, onLevel }: Props) {
  const t = useTranslations("protocols.classification");
  const tLevel = useTranslations("common.classification");
  const showToast = useToast();
  const [info, setInfo] = useState<ClassificationInfo | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<ClassificationInfo>(`/api/protocols/${protocolId}/classification`)
      .then((loaded) => {
        if (cancelled) return;
        setInfo(loaded);
        onLevel(loaded.level);
      })
      .catch(() => { if (!cancelled) setLoadFailed(true); });
    return () => { cancelled = true; };
  }, [protocolId, onLevel]);

  const reasons = info?.reasons.map((entry) => t(`reason.${entry}`)).join(", ") ?? "";
  // Kontaktdaten (1.17) gelten im offenen Protokoll sofort, die übrigen Gründe erst beim Abschliessen
  const contactsNow = info !== null && !info.final && info.reasons.includes("person_contacts");
  // Vertrauliche Liste (1.18, P5) gilt ebenfalls sofort
  const listNow = info !== null && !info.final && info.reasons.includes("confidential_list");
  const closeReasons = info?.reasons.filter((entry) => !(contactsNow && entry === "person_contacts") && !(listNow && entry === "confidential_list")) ?? [];
  const closeReasonText = closeReasons.map((entry) => t(`reason.${entry}`)).join(", ");
  const finalBelowContent = info !== null && info.final && info.reasons.length !== 0 && !(info.level >= CONFIDENTIAL);
  const canChoose = editable && info !== null && !info.final && (info.can_raise || info.can_lower);
  const minimumHint = info && info.classification_min > 1 ? t("minimumHint", { level: tLevel(levelKey(info.classification_min)) }) : null;

  async function submit(level: number, reason: string | null) {
    const saved = await browserApiFetch<ClassificationInfo>(`/api/protocols/${protocolId}/classification`, {
      method: "PUT",
      body: JSON.stringify({ classification: level, reason }),
      stepUpDescription: t("stepUpDescription"),
    });
    onLevel(saved.level);
    showToast(t("saved"), "success");
  }

  const notices = info !== null ? (
    <>
      {contactsNow ? <StatusBanner tone="warning" message={t("contactsNow", { level: tLevel(levelKey(CONFIDENTIAL)) })} /> : null}
      {listNow ? <StatusBanner tone="warning" message={t("listNow", { level: tLevel(levelKey(CONFIDENTIAL)) })} /> : null}
      {closeReasons.length > 0 && info.projected_minimum !== null && !info.final ? (
        <StatusBanner
          tone="warning"
          message={info.exception_active
            ? t("exceptionActive", { reasons: closeReasonText })
            : t("projectedMinimum", { reasons: closeReasonText, level: tLevel(levelKey(info.projected_minimum)) })}
        />
      ) : null}
      {finalBelowContent ? (
        <StatusBanner tone="info" message={info.exception_active ? t("exceptionActive", { reasons }) : t("legacyHint", { reasons })} />
      ) : null}
      {minimumHint && canChoose && info.can_lower ? <p className="field-help">{minimumHint}</p> : null}
      {editable && info.final ? <StatusBanner tone="info" message={t("finalHint")} /> : null}
    </>
  ) : null;

  return (
    <ClassificationDialog
      // Neu aufbauen, sobald der Stand da ist: Auswahl startet bei der gewählten Stufe des Protokolls
      key={info ? "ready" : "loading"}
      open
      onClose={onClose}
      current={info?.classification ?? null}
      effectiveLevel={info?.level}
      loading={info === null && !loadFailed}
      loadError={loadFailed ? t("loadFailed") : null}
      readOnly={!canChoose}
      canLower={info?.can_lower ?? false}
      lowerLockedReason={minimumHint ?? t("lowerLocked")}
      notices={notices}
      levelHelp={(key) => t(`levelHelp.${key}`)}
      rulesHelp={t("chooseHelp")}
      onSubmit={submit}
    />
  );
}
