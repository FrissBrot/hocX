"use client";

import { useEffect, useState } from "react";
import type { Route } from "next";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { EventFreeImportDialog } from "@/components/events/event-free-import-dialog";
import { ListFromFileDialog } from "@/components/lists/list-from-file-dialog";
import { ListImportDialog } from "@/components/lists/list-import-dialog";
import { useToast } from "@/contexts/toast-context";
import { browserApiBaseUrl, browserApiFetch } from "@/lib/api/client";
import type { ListImportSource, ReadingChoice } from "@/lib/lists/list-import";
import { NO_READING_CHOICE, sourceName } from "@/lib/lists/list-import";
import type { EventSummary, ParticipantSummary, StructuredListDefinition } from "@/types/api";

type Step =
  | { kind: "new" }
  | { kind: "append"; definition: StructuredListDefinition; choice: ReadingChoice }
  | { kind: "events"; file: File };

/**
 * Ablauf «In hocX übernehmen» (1.20, T1/T3; Entscheide O1-O5) für eine Quelle von ausserhalb: Datei-Detail unter
 * «Dateien» und Assistent übergeben sie an die Listen-Seite (lib/lists/import-handoff.ts), die diesen Ablauf per import()
 * lädt. Startet mit «Neue Liste aus Datei»; von dort «Einträge ergänzen» (bestehender Listen-Import mit derselben Quelle)
 * oder - bei einer erkannten Terminliste - der Termin-Import.
 */
export function ListImportFlow({
  source,
  onClose,
  initialName,
  initialTypes,
  origin = "dialog",
  onCreated,
  availableParticipants = [],
  availableEvents = [],
}: {
  source: ListImportSource;
  onClose: () => void;
  initialName?: string;
  initialTypes?: Parameters<typeof ListFromFileDialog>[0]["initialTypes"];
  origin?: "dialog" | "assistant";
  /** Liste angelegt bzw. ergänzt: Ziel-Liste und Stapel (Rückgängig im Dock). */
  onCreated?: (result: { listId: string; batchId: string | null; created: number; appended: boolean }) => void;
  availableParticipants?: ParticipantSummary[];
  availableEvents?: EventSummary[];
}) {
  const t = useTranslations("listsFromFile.flow");
  const showToast = useToast();
  const router = useRouter();
  const [step, setStep] = useState<Step>({ kind: "new" });
  const [opening, setOpening] = useState(false);

  useEffect(() => setStep({ kind: "new" }), [source]);

  async function append(listId: string, choice: ReadingChoice) {
    setOpening(true);
    try {
      const lists = await browserApiFetch<StructuredListDefinition[]>("/api/lists");
      const definition = lists.find((item) => item.id === listId);
      if (!definition) {
        showToast(t("listMissing"), "error");
        return;
      }
      setStep({ kind: "append", definition, choice });
    } catch {
      showToast(t("listMissing"), "error");
    } finally {
      setOpening(false);
    }
  }

  async function toEvents() {
    // Der Termin-Import liest eine Datei: aus «Dateien» mit den Rechten der Person geladen (wie das Öffnen)
    if (source.kind === "upload") {
      setStep({ kind: "events", file: source.file });
      return;
    }
    if (source.kind !== "stored") return;
    setOpening(true);
    try {
      const response = await fetch(`${browserApiBaseUrl}/api/stored-files/${encodeURIComponent(source.id)}/content`, { credentials: "include" });
      if (!response.ok) throw new Error(String(response.status));
      const blob = await response.blob();
      setStep({ kind: "events", file: new File([blob], sourceName(source), { type: blob.type }) });
    } catch {
      showToast(t("eventsFailed"), "error");
    } finally {
      setOpening(false);
    }
  }

  if (step.kind === "events") {
    return (
      <EventFreeImportDialog
        open
        initialFile={step.file}
        onClose={onClose}
        onImported={() => {
          onClose();
          router.push("/events" as Route);
        }}
      />
    );
  }
  if (step.kind === "append") {
    return (
      <ListImportDialog
        open
        onClose={() => setStep({ kind: "new" })}
        definition={step.definition}
        availableParticipants={availableParticipants}
        availableEvents={availableEvents}
        initialSource={source}
        initialChoice={step.choice}
        origin={origin}
        onImported={(result) => {
          onCreated?.({ listId: step.definition.id, batchId: result.batch_id ?? null, created: result.created, appended: true });
          if (!onCreated) router.push(`/lists?open=${encodeURIComponent(step.definition.id)}` as Route);
          onClose();
        }}
      />
    );
  }
  return (
    <ListFromFileDialog
      open={!opening || step.kind === "new"}
      onClose={onClose}
      availableParticipants={availableParticipants}
      availableEvents={availableEvents}
      initialSource={source}
      initialName={initialName}
      initialTypes={initialTypes}
      origin={origin}
      onAppend={(listId, _source, choice) => void append(listId, choice ?? NO_READING_CHOICE)}
      onTarget={(target) => {
        if (target === "events") void toEvents();
      }}
      onCreated={(result) => {
        if (onCreated) {
          onCreated({ listId: result.list_id, batchId: result.batch_id ?? null, created: result.created, appended: false });
          onClose();
        } else {
          window.location.assign(`/lists?open=${encodeURIComponent(result.list_id)}`);
        }
      }}
    />
  );
}
