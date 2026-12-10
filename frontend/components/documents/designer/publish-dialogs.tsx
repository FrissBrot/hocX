"use client";

import "@/app/styles/studio-dialogs.css";

// Veröffentlichen im Studio (Design 45feb388e3e2, Zustände 12 und 13, Studio P2): der Dialog
// «Veröffentlichen» mit Wirkung (Zuweisung, Protokollvorlagen), Änderungen gegenüber der
// veröffentlichten Fassung und Notiz für die Revisionen; das Popover «Veröffentlichen blockiert» mit
// den Fehlern und «Zeigen». Hinweise blockieren nie. Wird erst beim Öffnen geladen (designer.tsx).

import { RefObject, useEffect, useId, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { Popover } from "@/components/ui/popover";
import { Diagnostic, DocumentTemplateInfo, RevisionDiff, studioApi } from "@/lib/documents/api";

const NOTE_MAX = 300;

type Changes = { state: "loading" } | { state: "first" } | { state: "failed" } | { state: "done"; diff: RevisionDiff };

type ChangeKind = "modified" | "added" | "removed" | "moved";

/** Änderungen je Art («6 Elemente geändert, 1 neu»), leer = keine Änderungen. */
export function countChanges(diff: RevisionDiff): { kinds: { kind: ChangeKind; count: number }[]; settings: boolean } {
  const kinds = (["modified", "added", "removed", "moved"] as const)
    .map((kind) => ({ kind, count: diff.nodes.filter((node) => node.change === kind).length }))
    .filter((item) => item.count > 0);
  return { kinds, settings: diff.settings.length > 0 || diff.masters.length > 0 };
}

export function PublishDialog({ template, onClose, onConfirm }: { template: DocumentTemplateInfo; onClose: () => void; onConfirm: (note: string | null) => Promise<void> }) {
  const t = useTranslations("documentStudio");
  const noteId = useId();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [changes, setChanges] = useState<Changes>({ state: "loading" });
  const published = template.published_revision?.id ?? null;
  const draft = template.draft_revision?.id ?? null;

  useEffect(() => {
    if (!published || !draft) {
      setChanges({ state: "first" });
      return;
    }
    let active = true;
    studioApi
      .compare(template.id, published, draft)
      .then((diff) => active && setChanges({ state: "done", diff }))
      .catch(() => active && setChanges({ state: "failed" }));
    return () => {
      active = false;
    };
  }, [template.id, published, draft]);

  const usedIn = template.used_in ?? [];
  const affects: string[] = [];
  if (template.is_default) affects.push(t("dialogs.publish.affectsDefault", { type: t(`docType.${template.document_type}`) }));
  if (usedIn.length > 0) affects.push(t("dialogs.publish.affectsSessions", { count: usedIn.length, names: usedIn.map((item) => item.name).join(", ") }));
  const summary =
    changes.state === "loading"
      ? t("dialogs.publish.loading")
      : changes.state === "first"
        ? t("dialogs.publish.firstPublish")
        : changes.state === "failed"
          ? t("dialogs.publish.changesUnknown")
          : (() => {
              const counted = countChanges(changes.diff);
              const parts = counted.kinds.map((item) => t(`dialogs.publish.${item.kind}`, { count: item.count }));
              if (counted.settings) parts.push(t("dialogs.publish.settings"));
              return parts.join(", ") || t("dialogs.publish.noChanges");
            })();

  return (
    <Modal className="studio-modal" open onClose={onClose} title={t("dialogs.publish.title")} description={t("dialogs.publish.effect")}>
      <ModalSaveForm
        className="u-grid u-gap-4"
        onSubmit={async (event) => {
          event.preventDefault();
          setBusy(true);
          try {
            await onConfirm(note.trim() || null);
          } finally {
            setBusy(false);
          }
        }}
      >
        <div className="field-stack">
          <span className="field-label">{t("dialogs.publish.affects")}</span>
          {affects.length > 0 ? (
            <ul className="u-m0 u-grid u-gap-1">
              {affects.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          ) : (
            <span className="field-help">{t("dialogs.publish.affectsNone")}</span>
          )}
        </div>
        <div className="field-stack">
          <span className="field-label">{t("dialogs.publish.changes")}</span>
          <span aria-live="polite">{summary}</span>
        </div>
        <div className="field-stack">
          <label className="field-label" htmlFor={noteId}>
            {t("dialogs.publish.note")}
          </label>
          <textarea id={noteId} value={note} maxLength={NOTE_MAX} rows={3} aria-describedby={`${noteId}-help`} onChange={(event) => setNote(event.target.value)} />
          <span id={`${noteId}-help`} className="field-help">
            {t("dialogs.publish.noteHelp")}
          </span>
        </div>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>
            {t("common.cancel")}
          </button>
          <button type="submit" className="button-primary" disabled={busy}>
            {t("toolbar.publish")}
          </button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}

/** Popover am Knopf «Veröffentlichen»: Fehler mit «Zeigen», darunter wie viele Hinweise es gibt
 * (die blockieren nicht). */
export function PublishBlockedPopover({
  anchorRef,
  onClose,
  diagnostics,
  labelFor,
  onShow,
}: {
  anchorRef: RefObject<HTMLElement | null>;
  onClose: () => void;
  diagnostics: Diagnostic[];
  labelFor: (item: Diagnostic) => string;
  onShow: (nodeId: string) => void;
}) {
  const t = useTranslations("documentStudio");
  const errors = diagnostics.filter((item) => item.severity === "error");
  const warnings = diagnostics.length - errors.length;
  return (
    <Popover open onOpenChange={(open) => !open && onClose()} anchorRef={anchorRef} align="end" role="dialog" label={t("dialogs.blocked.title")} className="studio-blocked">
      <strong>{t("dialogs.blocked.title")}</strong>
      <p className="u-m0">{t("dialogs.blocked.errors", { count: errors.length })}</p>
      <ul className="studio-diagnostics">
        {errors.map((item, index) => (
          <li key={`${item.node_id}-${item.code}-${index}`} className="u-flex u-between u-center u-gap-2">
            <span className="u-minw-0">{labelFor(item)}</span>
            {item.node_id ? (
              <button
                type="button"
                className="button-secondary"
                onClick={() => {
                  onShow(item.node_id as string);
                  onClose();
                }}
              >
                {t("dialogs.blocked.show")}
              </button>
            ) : null}
          </li>
        ))}
      </ul>
      {warnings > 0 ? <p className="field-help u-m0">{t("dialogs.blocked.warnings", { count: warnings })}</p> : null}
    </Popover>
  );
}
