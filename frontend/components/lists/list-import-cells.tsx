"use client";

import { useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { apiErrorCode, apiErrorMessage } from "@/lib/api/error-message";
import { useToast } from "@/contexts/toast-context";
import { choiceKey, downloadImportErrors, ListImportCell, ListImportPreview, ListImportRow, ListImportToken, willCreatePerson } from "@/lib/lists/list-import";
import { formatDate } from "@/lib/utils/format";
import type { EventSummary, ListColumn, ParticipantSummary } from "@/types/api";

/**
 * Vorschau-Zellen des Listen-Imports (1.15), gemeinsam für «Importieren» in eine bestehende Liste
 * und «Neue Liste aus Datei» (1.16): Personen/Termine je Wert mit Status, Auswahl bei mehrdeutigen
 * oder nicht gefundenen Werten, Zählung der offenen Werte und Fehlermeldungen.
 */

type Option = { id: string; label: string };
type Choices = Record<string, string>;

function eventOptionLabel(event: EventSummary): string {
  const end = event.event_end_date && event.event_end_date !== event.event_date ? ` – ${formatDate(event.event_end_date)}` : "";
  return `${formatDate(event.event_date)}${end} – ${event.title}`;
}

/** Fehlercodes des Listen-Imports stehen im Listen-Namespace, die allgemeinen Tabellen-Codes in common. */
export function useListImportError() {
  const t = useTranslations("lists");
  const tCommon = useTranslations("common");
  return (error: unknown, fallback: string): string => {
    const code = apiErrorCode(error);
    if (code?.startsWith("list_import_")) return apiErrorMessage(error, t, "import.errors", fallback);
    return apiErrorMessage(error, tCommon, "csvImportErrors", fallback);
  };
}

export function useListImportCells({
  columns,
  choices,
  setChoices,
  createPeople,
  availableParticipants,
  availableEvents,
}: {
  columns: ListColumn[];
  choices: Choices;
  setChoices: (update: (current: Choices) => Choices) => void;
  createPeople: boolean;
  availableParticipants: ParticipantSummary[];
  availableEvents: EventSummary[];
}) {
  const t = useTranslations("lists");
  const columnById = useMemo(() => new Map(columns.map((column) => [column.id, column])), [columns]);
  const personOptions = useMemo<Option[]>(
    () => availableParticipants.map((person) => ({ id: person.id, label: person.display_name })),
    [availableParticipants]
  );
  const eventOptions = useMemo<Option[]>(() => availableEvents.map((event) => ({ id: event.id, label: eventOptionLabel(event) })), [availableEvents]);

  function tokenControl(column: ListColumn, rowIndex: number, tokenIndex: number, token: ListImportToken) {
    if (token.status === "ok") return <span>{token.label ?? token.text}</span>;
    if (token.status === "newOption") {
      return (
        <span>
          {token.label ?? token.text} <Badge variant="info">{t("import.token.newOption")}</Badge>
        </span>
      );
    }
    if (token.status === "invalid") {
      // Passt nicht zum Typ: Zelle bleibt leer und erscheint in den Fehlerzeilen (Entscheid F8)
      return (
        <span>
          <span className="list-import-invalid">{token.text}</span>{" "}
          <Badge variant="warning">{t(`import.invalid.${token.reason ?? "invalid"}`)}</Badge>
        </span>
      );
    }
    if (token.status === "notAllowed") {
      return (
        <span>
          {token.text} <Badge variant="warning">{t("import.token.notAllowed")}</Badge>
        </span>
      );
    }
    const key = choiceKey(rowIndex, column.id, tokenIndex);
    const options: Option[] =
      token.status === "ambiguous"
        ? token.candidates.map((candidate) => ({
            id: candidate.id,
            label: candidate.inactive ? t("import.token.inactiveLabel", { name: candidate.label }) : candidate.label,
          }))
        : column.value_type === "event"
          ? eventOptions
          : personOptions;
    const creates = !choices[key] && willCreatePerson(column.value_type, token, createPeople);
    return (
      <span className="import-cell-tokens">
        <span>
          {token.text}{" "}
          <Badge variant={creates ? "info" : "warning"}>
            {creates ? t("import.token.willCreate") : token.status === "ambiguous" ? t("import.token.ambiguous") : t("import.token.notFound")}
          </Badge>
        </span>
        <SearchableSelect
          options={options}
          getId={(option) => option.id}
          getLabel={(option) => option.label}
          value={choices[key] ?? null}
          nullLabel={creates ? t("import.token.createOption") : t("import.token.leaveEmpty")}
          triggerProps={{ "aria-label": t("import.token.chooseFor", { value: token.text }) }}
          onChange={(option) =>
            setChoices((current) => {
              const next = { ...current };
              if (option) next[key] = option.id;
              else delete next[key];
              return next;
            })
          }
        />
      </span>
    );
  }

  function renderCell(rowIndex: number, column: ListColumn, cell: ListImportCell | undefined) {
    if (!cell) return <span className="muted">–</span>;
    if (column.value_type === "text" && !cell.tokens.length) return cell.text;
    return cell.tokens.map((token, tokenIndex) => (
      <div key={tokenIndex}>{tokenControl(column, rowIndex, tokenIndex, token)}</div>
    ));
  }

  function remainingOpen(preview: ListImportPreview): number {
    let open = 0;
    for (const row of preview.rows) {
      for (const cell of row.cells) {
        const column = columnById.get(cell.column_id);
        if (!column) continue;
        cell.tokens.forEach((token, tokenIndex) => {
          if (token.status === "ok" || token.status === "newOption" || token.status === "invalid" || choices[choiceKey(row.index, column.id, tokenIndex)]) return;
          if (willCreatePerson(column.value_type, token, createPeople)) return;
          open += 1;
        });
      }
    }
    return open;
  }

  /** Pflichtspalten einer neuen Zeile, die nach der Auswahl in der Vorschau noch fehlen. */
  function rowSkipped(row: ListImportRow): boolean {
    if (row.action !== "create" || !row.missing_required?.length) return false;
    const cells = new Map(row.cells.map((cell) => [cell.column_id, cell]));
    return row.missing_required.some((key) => {
      const cell = cells.get(key);
      const column = columnById.get(key);
      if (!cell || !column || !cell.tokens.length) return true;
      // Person/Termin: gilt als gefüllt, sobald ein Wert gewählt ist oder angelegt wird
      return !cell.tokens.some((token, tokenIndex) =>
        token.status !== "invalid" && (Boolean(choices[choiceKey(row.index, key, tokenIndex)]) || willCreatePerson(column.value_type, token, createPeople)));
    });
  }

  function invalidCount(preview: ListImportPreview): number {
    return preview.rows.reduce((sum, row) => sum + row.cells.reduce((inner, cell) => inner + cell.tokens.filter((token) => token.status === "invalid").length, 0), 0);
  }

  return { columnById, renderCell, remainingOpen, rowSkipped, invalidCount };
}

/** Knöpfe «Fehlerzeilen herunterladen» (CSV/Excel). `form` baut die Anfrage wie die Vorschau. */
export function ImportErrorsDownload({ path, form, fileName }: { path: string; form: (format: "csv" | "xlsx") => FormData | null; fileName: string }) {
  const t = useTranslations("lists");
  const showToast = useToast();
  const [busy, setBusy] = useState(false);

  async function download(format: "csv" | "xlsx") {
    const body = form(format);
    if (!body) return;
    setBusy(true);
    try {
      await downloadImportErrors(path, body, `${fileName}.${format}`);
    } catch {
      showToast(t("import.errorFile.failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className="list-import-error-download" role="group" aria-label={t("import.errorFile.label")}>
      <span className="muted">{t("import.errorFile.label")}</span>
      <button type="button" className="button-ghost" disabled={busy} onClick={() => void download("csv")}>{t("import.errorFile.csv")}</button>
      <button type="button" className="button-ghost" disabled={busy} onClick={() => void download("xlsx")}>{t("import.errorFile.xlsx")}</button>
    </span>
  );
}
