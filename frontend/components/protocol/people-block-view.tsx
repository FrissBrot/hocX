"use client";

import { useTranslations } from "next-intl";

import { StructuredListTable } from "@/components/lists/structured-list-table";
import { peopleNameGroups, type PeopleSnapshot } from "@/lib/protocol/people-block";
import { formatDate } from "@/lib/utils/format";
import type { StructuredListDefinition, StructuredListEntry } from "@/types/api";

// Anzeige des Blocks «Personen anzeigen» (1.17, P4) im Protokoll: aus der Momentaufnahme, nie live.
// Tabelle und Gruppen über die Listen-Tabelle, Namensliste kompakt je Gruppe. «Daten aktualisieren»
// nur im offenen Protokoll (Backend prüft Rechte und Status erneut).

type Props = {
  blockId: string;
  snapshot: PeopleSnapshot | undefined;
  display: string;
  canRefresh: boolean;
  onRefresh: () => void;
  onUndo: () => void;
};

const noop = () => Promise.resolve(false);

export function PeopleBlockView({ blockId, snapshot, display, canRefresh, onRefresh, onUndo }: Props) {
  const t = useTranslations("protocols.editor.blocks.people");
  const tProtocols = useTranslations("protocols");
  const meta = snapshot?.people_meta ?? {};
  const columns = snapshot?.columns ?? [];
  const hidden = (meta.hidden_columns ?? []).map((key) => columns.find((column) => column.id === key)?.title ?? key);
  const actions = canRefresh ? (
    <div className="list-snapshot-banner">
      <button type="button" className="list-snapshot-refresh-button" onClick={onRefresh}>{tProtocols("refreshDataAction")}</button>
      {snapshot?.previous ? <button type="button" className="list-snapshot-undo-button" onClick={onUndo}>{tProtocols("undoAction")}</button> : null}
    </div>
  ) : null;
  if (!snapshot || !Array.isArray(snapshot.entries)) {
    return <div className="grid">{actions}<p className="muted">{t("empty")}</p></div>;
  }
  const notes = (
    <>
      {meta.known_from ? <p className="field-help">{t("knownFrom", { date: formatDate(meta.known_from) })}</p> : null}
      {hidden.length ? <p className="field-help">{t("hiddenColumns", { columns: hidden.join(", ") })}</p> : null}
    </>
  );
  if (display === "names") {
    const groups = peopleNameGroups(snapshot);
    return (
      <div className="grid">
        {actions}
        {groups.length === 0 ? <p className="muted">{t("empty")}</p> : null}
        {groups.map(({ group, names }) => (
          <p key={group || "-"}>
            {meta.group_column ? <strong>{group || t("noGroup")}: </strong> : null}
            {names.length ? names.join(", ") : <span className="muted">{t("vacant")}</span>}
          </p>
        ))}
        {notes}
      </div>
    );
  }
  const definition: StructuredListDefinition = {
    id: blockId, tenant_id: "", name: "", description: null, columns, label_column_id: snapshot.label_column_id,
    responsible_column_id: null, is_active: true, content_version: 0, created_at: "", updated_at: "",
  };
  const entries: StructuredListEntry[] = snapshot.entries.map((entry) => ({
    id: entry.id, list_definition_id: blockId, sort_index: entry.sort_index, values: entry.values ?? {}, created_at: "", updated_at: "",
  }));
  return (
    <div className="grid">
      {actions}
      <StructuredListTable
        definition={definition}
        entries={entries}
        availableParticipants={[]}
        availableEvents={[]}
        editable={false}
        emptyMessage={t("empty")}
        groupByColumn={display === "groups" && meta.group_column ? meta.group_column : ""}
        onCreateEntry={noop}
        onUpdateEntry={noop}
        onDeleteEntry={() => Promise.resolve()}
      />
      {notes}
    </div>
  );
}
