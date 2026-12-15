"use client";

import "@/app/styles/editor-popups.css";

import { useEffect, useId, useState } from "react";
import { useTranslations } from "next-intl";

import { ClassificationBadge } from "@/components/ui/classification-badge";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { MIN_REASON_LENGTH } from "@/components/ui/reason-dialog";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import type { ProtocolClassification as ClassificationInfo } from "@/types/api";

// «Klassifizierung» und «Stufe senken» des Protokolls (1.17, Design «Popups im Editor»): Stufen als
// Optionskarten statt Auswahlliste; Senken ist ein eigener Schritt mit Begründung und rotem Knopf, die
// Bestätigung mit dem zweiten Faktor zeigt der API-Client (Step-up). Nachgeladen aus
// protocol-classification.tsx beim ersten Öffnen (Budget der Protokollseite).

// Stufen, die am Protokoll wählbar sind (1 intern, 2 vertraulich); «öffentlich» folgt mit «veröffentlichen»
const SELECTABLE = [1, 2] as const;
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
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const ids = useId();
  const [info, setInfo] = useState<ClassificationInfo | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [choice, setChoice] = useState<number | null>(null);
  const [lowering, setLowering] = useState(false);
  const [reason, setReason] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<ClassificationInfo>(`/api/protocols/${protocolId}/classification`)
      .then((loaded) => {
        if (cancelled) return;
        setInfo(loaded);
        setChoice(loaded.classification);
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
  const changed = info !== null && choice !== null && choice !== info.classification;
  const reasonMissing = reason.trim().length < MIN_REASON_LENGTH;

  async function submit() {
    if (!info || choice === null || !changed || saving) return;
    if (choice < info.classification && !lowering) {
      setLowering(true);
      return;
    }
    setSaving(true);
    try {
      const saved = await browserApiFetch<ClassificationInfo>(`/api/protocols/${protocolId}/classification`, {
        method: "PUT",
        body: JSON.stringify({ classification: choice, reason: lowering ? reason.trim() : null }),
        stepUpDescription: t("stepUpDescription"),
      });
      onLevel(saved.level);
      showToast(t("saved"), "success");
      onClose();
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("saveFailed")), "error");
    } finally {
      setSaving(false);
    }
  }

  const options = (
    <div className="popup-options" role="radiogroup" aria-labelledby={`${ids}-level`}>
      {SELECTABLE.map((value) => (
        <label key={value} className="popup-option">
          <input type="radio" name={`${ids}-level`} checked={choice === value} disabled={saving} onChange={() => setChoice(value)} />
          <ClassificationBadge level={value} />
          <span className="popup-option-text">
            <strong>{tLevel(levelKey(value))}</strong>
            <small>{t(`optionHelp.${levelKey(value)}`)}</small>
          </span>
        </label>
      ))}
    </div>
  );

  const cancel = <button type="button" className="button-secondary" onClick={onClose} disabled={saving}>{tCommon("cancel")}</button>;

  if (lowering && info) {
    return (
      <Modal
        open
        size="m"
        icon="lock"
        tone="danger"
        onClose={onClose}
        title={t("lowerTitle")}
        footer={
          <div className="modal-footer-actions">
            {cancel}
            <button type="button" className="button-danger" disabled={saving || reasonMissing || !changed} onClick={() => void submit()}>
              {t("lowerConfirm")}
            </button>
          </div>
        }
      >
        <div className="grid">
          <span className="visually-hidden" id={`${ids}-level`}>{t("label")}</span>
          {options}
          <label className="field-stack">
            <span className="field-label">{t("reasonLabel")} *</span>
            <textarea value={reason} maxLength={1000} rows={3} required autoFocus placeholder={t("reasonPlaceholder")} onChange={(event) => setReason(event.target.value)} />
          </label>
          <StatusBanner tone="warning" message={`${t("lowerDescription")} ${t("lowerMfa")}`} />
        </div>
      </Modal>
    );
  }

  return (
    <Modal
      open
      size="m"
      icon="lock"
      onClose={onClose}
      title={t("modalTitle")}
      footer={
        <div className="modal-footer-actions">
          {canChoose ? (
            <>
              {cancel}
              <button type="button" className="button-primary" disabled={saving || !changed} onClick={() => void submit()}>
                {tCommon("save")}
              </button>
            </>
          ) : (
            <button type="button" className="button-secondary" onClick={onClose}>{tCommon("close")}</button>
          )}
        </div>
      }
    >
      <div className="grid">
        {loadFailed ? <p className="field-help">{t("loadFailed")}</p> : null}
        {info === null && !loadFailed ? <p className="field-help">{t("loading")}</p> : null}
        {info !== null ? (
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
            {info.classification_min > 1 ? <p className="field-help">{t("minimumHint", { level: tLevel(levelKey(info.classification_min)) })}</p> : null}
            {canChoose ? (
              <>
                <span className="field-label" id={`${ids}-level`}>{t("label")}</span>
                {options}
                <p className="field-help">{t("chooseHelp")}</p>
              </>
            ) : (
              <p className="classification-current">
                <ClassificationBadge level={info.level} />
                <span>{t(`levelHelp.${levelKey(info.level)}`)}</span>
              </p>
            )}
            {editable && info.final ? <p className="field-help">{t("finalHint")}</p> : null}
          </>
        ) : null}
      </div>
    </Modal>
  );
}
