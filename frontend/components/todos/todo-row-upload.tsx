"use client";

import { useCallback, useState, type DragEvent } from "react";
import { useTranslations } from "next-intl";

import { useToast } from "@/contexts/toast-context";
import { TODO_STATUS } from "@/components/protocol/protocol-editor-shared";
import { UploadIcon } from "@/components/todos/todo-overview-parts";
import { submissionDone, uploadTodoSubmissionFiles } from "@/components/todos/todo-submission-upload";
import type { TodoListItem } from "@/types/api";

/**
 * «Datei hochladen» direkt in der Pendenzenliste (Design «Meine Aufgaben Upload», 1.17): runder
 * Knopf in der ersten Spalte, Link in der Quellzeile, Datei auf die Zeile ziehen. Knopf und Link
 * öffnen den Dialog wie bisher (Tastatur-Weg); das Ziehen lädt über denselben Weg wie die
 * Ablagefläche im Dialog hoch (POST /protocol-todos/{id}/submission-upload, gleiche Rechte und
 * Prüfungen, todo-submission-upload.ts).
 */

/** Zieht jemand Dateien (nicht Text oder eine Board-Karte)? */
function draggingFiles(event: DragEvent): boolean {
  return Array.from(event.dataTransfer?.types ?? []).includes("Files");
}

export function useTodoRowUpload(onTodoDone: (todoId: string) => void) {
  const t = useTranslations("todos");
  const showToast = useToast();
  const [dropId, setDropId] = useState<string | null>(null);
  const [uploadingId, setUploadingId] = useState<string | null>(null);
  // Zuletzt hochgeladene Datei je Pendenz: «✓ Inserat.pdf hochgeladen» in der Quellzeile
  const [uploaded, setUploaded] = useState<Record<string, string>>({});

  const upload = useCallback(async (todoId: string, files: File[]) => {
    if (!files.length) return;
    setUploadingId(todoId);
    try {
      const outcome = await uploadTodoSubmissionFiles(todoId, files, (name) => t("collect.uploadFailed", { name }));
      if (outcome.warnings.length) showToast(outcome.warnings.join(" "), "error");
      if (outcome.uploaded.length) {
        const [name] = outcome.uploaded;
        setUploaded((current) => ({ ...current, [todoId]: name }));
        showToast(t("v2.rowUploaded", { name, count: outcome.uploaded.length }), "success");
        // Erledigt, sobald eine geprüfte Datei da ist; sonst erledigt der Virenscan sie später
        if (submissionDone(outcome.status)) onTodoDone(todoId);
      }
      if (outcome.error) showToast(outcome.error, "error");
    } finally {
      setUploadingId(null);
      setDropId(null);
    }
  }, [onTodoDone, showToast, t]);

  /** Handler für die Zeile; ohne Upload-Möglichkeit keine. */
  const rowDropProps = useCallback((todoId: string, enabled: boolean) => {
    if (!enabled) return {};
    return {
      onDragEnter: (event: DragEvent<HTMLTableRowElement>) => {
        if (!draggingFiles(event) || uploadingId) return;
        event.preventDefault();
        setDropId(todoId);
      },
      onDragOver: (event: DragEvent<HTMLTableRowElement>) => {
        if (!draggingFiles(event) || uploadingId) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "copy";
        if (dropId !== todoId) setDropId(todoId);
      },
      onDragLeave: (event: DragEvent<HTMLTableRowElement>) => {
        // Wechsel zwischen Zellen der Zeile ist kein Verlassen
        if (event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return;
        setDropId((current) => (current === todoId ? null : current));
      },
      onDrop: (event: DragEvent<HTMLTableRowElement>) => {
        if (!draggingFiles(event)) return;
        event.preventDefault();
        if (uploadingId) return;
        void upload(todoId, Array.from(event.dataTransfer.files));
      },
    };
  }, [dropId, upload, uploadingId]);

  return { dropId, uploadingId, uploaded, rowDropProps };
}

/** Lokaler Stand nach dem Hochladen: Pendenz erledigt (wie der Abgleich im Backend). */
export function markTodoDone(todo: TodoListItem): TodoListItem {
  return { ...todo, todo_status_code: "done", todo_status_id: TODO_STATUS.done, completed_at: new Date().toISOString() };
}

/** Runder Knopf in der ersten Spalte (statt Abhak-Feld bzw. Zeichen): öffnet den Dialog. */
export function TodoUploadMark({ task, onOpen }: { task: string; onOpen: () => void }) {
  const t = useTranslations("todos");
  return (
    <button
      type="button"
      className="button-icon-soft todo-v2-upload-mark"
      aria-label={t("v2.uploadFileFor", { task })}
      title={t("v2.uploadFile")}
      onClick={(event) => {
        event.stopPropagation();
        onOpen();
      }}
    >
      <UploadIcon />
    </button>
  );
}

/** Link «Datei hochladen» in der Quellzeile, leiser Zusatz «oder hierher ziehen» (nicht mobil). */
export function TodoUploadSourceLink({ task, onOpen }: { task: string; onOpen: () => void }) {
  const t = useTranslations("todos");
  return (
    <span className="todo-v2-upload-source">
      <button
        type="button"
        className="table-row-link todo-v2-upload-link"
        aria-label={t("v2.uploadFileFor", { task })}
        onClick={(event) => {
          event.stopPropagation();
          onOpen();
        }}
      >
        <UploadIcon />
        {t("v2.uploadFile")}
      </button>
      <span className="todo-v2-upload-or">{t("v2.orDragHere")}</span>
    </span>
  );
}

/** Hinweis in der Zeile, solange eine Datei darüber liegt bzw. hochlädt. */
export function TodoDropHint({ uploading }: { uploading: boolean }) {
  const t = useTranslations("todos");
  return (
    <div className="todo-v2-drop" aria-hidden="true">
      <UploadIcon />
      <strong>{uploading ? t("collect.uploading") : t("v2.dropToUpload")}</strong>
    </div>
  );
}

/** «✓ Inserat.pdf hochgeladen» in der Quellzeile nach dem Ziehen. */
export function TodoUploadedNote({ name }: { name: string }) {
  const t = useTranslations("todos");
  return (
    <span className="todo-v2-uploaded">
      <svg className="todo-v2-icon" viewBox="0 0 16 16" fill="none" aria-hidden="true">
        <path d="M3.5 8.5l3 3 6-6.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      {t("v2.rowUploaded", { name, count: 1 })}
    </span>
  );
}
