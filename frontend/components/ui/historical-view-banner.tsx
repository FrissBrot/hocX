"use client";

import { FormEvent, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { HelpPopover } from "@/components/ui/help-popover";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { MIN_REASON_LENGTH } from "@/components/ui/reason-dialog";

type HistoricalViewBannerProps = {
  cycleConfigName: string;
  cycleYear: number;
  isEdited: boolean;
  editUnlocked: boolean;
  /** «Abgeschlossene Daten ändern» (history.edit, 1.13): ohne das Recht kein Freischalten. */
  canUnlock: boolean;
  onRequestUnlock: () => void;
};

/** Persistent warning shown while a table overview is displaying a historical
 * snapshot instead of live data - read-only by default, editable only after the user
 * explicitly confirms HistoricalEditConfirmModal below (see useHistoricalSnapshot's
 * editUnlocked). */
export function HistoricalViewBanner({ cycleConfigName, cycleYear, isEdited, editUnlocked, canUnlock, onRequestUnlock }: HistoricalViewBannerProps) {
  const t = useTranslations("protocols.historicalBanner");
  return (
    <div className="historical-view-banner">
      <div>
        <strong>{t("title", { name: cycleConfigName, year: cycleYear })}</strong>{" "}
        <HelpPopover topic={t("helpTopic")} docs={{ page: "protokolle", anchor: "historisch" }}>{t("help")}</HelpPopover>
        <p className="muted">
          {t("frozenNotice")}
          {isEdited ? t("editedNotice") : ""}
        </p>
      </div>
      {!editUnlocked && canUnlock && (
        <button type="button" className="button-ghost button-secondary" onClick={onRequestUnlock}>
          {t("unlockEdit")}
        </button>
      )}
    </div>
  );
}

type ReconstructionBannerProps = {
  cycleConfigName: string;
  cycleYear: number;
  source: { kind: "live" | "snapshot"; cycleYear: number | null } | null;
  isConfirming: boolean;
  onConfirm: () => void;
  onCancel: () => void;
};

/** Shown while reconstructing a genuine snapshot gap (a real, ended period with no
 * snapshot yet - see TableSnapshotCycleSummary.has_snapshot) for the selected list. The
 * table is directly editable here (not gated behind an unlock step like
 * HistoricalViewBanner) since nothing has been frozen yet - it's a fresh draft,
 * pre-filled from the nearest available source, until "Bestätigen" writes it. */
export function ReconstructionBanner({ cycleConfigName, cycleYear, source, isConfirming, onConfirm, onCancel }: ReconstructionBannerProps) {
  const t = useTranslations("protocols.historicalBanner");
  const sourceLabel = source ? (source.kind === "live" ? t("sourceLive") : t("sourceCycle", { year: source.cycleYear ?? "" })) : "…";
  return (
    <div className="historical-view-banner">
      <div>
        <strong>{t("missingSnapshotTitle", { name: cycleConfigName, year: cycleYear })}</strong>
        <p className="muted">
          {t("missingSnapshotBody", { source: sourceLabel })}
        </p>
      </div>
      <div className="table-toolbar-actions">
        <button type="button" className="button-ghost button-secondary" onClick={onCancel}>
          {t("cancel")}
        </button>
        <button type="button" className="button-secondary" onClick={onConfirm} disabled={isConfirming}>
          {isConfirming ? "…" : t("confirm")}
        </button>
      </div>
    </div>
  );
}

type HistoricalEditConfirmModalProps = {
  open: boolean;
  onCancel: () => void;
  /** Bestätigt mit Pflicht-Begründung (1.13); sie geht mit jeder Änderung ins Audit. */
  onConfirm: (reason: string) => void;
};

/** The explicit warning gate itself - confirming is what flips useHistoricalSnapshot's
 * editUnlocked to true. Nothing on a historical view can be saved or deleted before
 * this has been confirmed once for the current cycle selection. */
export function HistoricalEditConfirmModal({ open, onCancel, onConfirm }: HistoricalEditConfirmModalProps) {
  const t = useTranslations("protocols.historicalBanner");
  const tCommon = useTranslations("common");
  const [reason, setReason] = useState("");
  useEffect(() => {
    if (open) setReason("");
  }, [open]);
  const valid = reason.trim().length >= MIN_REASON_LENGTH;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (valid) onConfirm(reason.trim());
  }

  return (
    <Modal
      open={open}
      onClose={onCancel}
      onEscape={onCancel}
      title={t("editConfirmTitle")}
      description={t("editConfirmDescription")}
    >
      <ModalSaveForm className="grid" onSubmit={submit}>
        <label className="field-stack">
          <span className="field-label">{tCommon("reasonDialog.label")}</span>
          <textarea value={reason} rows={3} maxLength={1000} required autoFocus onChange={(event) => setReason(event.target.value)} />
          <span className="field-help">{t("editReasonHelp")}</span>
        </label>
        <div className="table-toolbar-actions">
          <button type="button" className="button-secondary button-ghost" onClick={onCancel}>
            {t("cancel")}
          </button>
          <button data-modal-save type="submit" className="button-secondary button-danger" disabled={!valid}>
            {t("editAnyway")}
          </button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}
