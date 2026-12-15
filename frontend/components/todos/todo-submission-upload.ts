import { ApiError, browserApiFetch } from "@/lib/api/client";
import type { TodoSubmissionStatus } from "@/types/api";

/**
 * Dateien für die Abgabe einer Pendenz hochladen (1.14, B1): eine Datei je Anfrage an
 * POST /api/protocol-todos/{id}/submission-upload. Gemeinsamer Weg für die Ablagefläche im Dialog
 * und das Ziehen auf eine Zeile in «Meine Aufgaben» (1.17); Rechte, Dateityp, Grösse, Anzahl,
 * Virenscan und Quarantäne prüft allein der Server.
 */
export type TodoUploadOutcome = {
  /** Letzter Stand der Abgabe (null: nichts hochgeladen) */
  status: TodoSubmissionStatus | null;
  /** Namen der angenommenen Dateien */
  uploaded: string[];
  /** Hinweise des Servers zu einzelnen Dateien (übergangen, abgelehnt) */
  warnings: string[];
  /** Abbruch: Meldung des Servers bzw. ``failedMessage`` */
  error: string | null;
};

export async function uploadTodoSubmissionFiles(
  todoId: string,
  files: File[],
  failedMessage: (name: string) => string,
  onStatus?: (status: TodoSubmissionStatus) => void,
): Promise<TodoUploadOutcome> {
  const outcome: TodoUploadOutcome = { status: null, uploaded: [], warnings: [], error: null };
  for (const file of files) {
    const form = new FormData();
    form.append("files", file);
    try {
      const result = await browserApiFetch<{ status: TodoSubmissionStatus; errors: string[] }>(
        `/api/protocol-todos/${todoId}/submission-upload`, { method: "POST", body: form, timeoutMs: 120_000 },
      );
      outcome.status = result.status;
      onStatus?.(result.status);
      if (result.errors.length) outcome.warnings.push(...result.errors);
      else outcome.uploaded.push(file.name);
    } catch (error) {
      const detail = error instanceof ApiError ? (error.detail as { message?: unknown } | undefined) : undefined;
      outcome.error = typeof detail?.message === "string" ? detail.message : failedMessage(file.name);
      break;
    }
  }
  return outcome;
}

/** Eingereicht = mindestens eine geprüfte Datei (wie element_has_clean_files im Backend). */
export function submissionDone(status: TodoSubmissionStatus | null): boolean {
  return !!status && status.files.some((file) => file.scan_status === "clean");
}
