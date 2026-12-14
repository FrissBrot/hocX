"use client";

import { useEffect, useId, useState } from "react";
import { useTranslations } from "next-intl";

import { SearchableMultiSelect } from "@/components/ui/searchable-select";
import { browserApiFetch } from "@/lib/api/client";
import { roleName } from "@/lib/permissions";
import type { ParticipantSummary, RoleRef } from "@/types/api";

/**
 * «Verantwortlich» im Dialog «Neue Pendenz» (1.15, Paket E, Design s5): Personen als Chips mit ×,
 * dahinter die Auswahl «Person oder Gruppe …». Eine Gruppe (Rolle oder Kreis, Entscheid E4) fügt ihre
 * heutigen Personen einmalig als einzelne Zuständige ein - ohne spätere Nachführung.
 */

/** Antwort von GET /api/todo-assign-groups (backend schemas/todo_assign_group.py). */
export type TodoAssignGroup = {
  kind: "role" | "circle";
  id: string;
  name: string | null;
  system_key: string | null;
  participant_ids: string[];
  /** 1.16: Kreis aus einer Liste (Beschriftung «aus Liste») */
  from_list?: boolean;
};

/** Gruppen laden (nur wer Pendenzen erstellt und Personen sieht; das Backend liefert nur, was die
 * Person anderswo auch sieht - sonst eine leere Liste). Fehler: ohne Gruppen weiter. */
export function useTodoAssignGroups(enabled: boolean): TodoAssignGroup[] {
  const [groups, setGroups] = useState<TodoAssignGroup[]>([]);
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    browserApiFetch<TodoAssignGroup[]>("/api/todo-assign-groups")
      .then((result) => { if (active) setGroups(result); })
      .catch(() => { if (active) setGroups([]); });
    return () => { active = false; };
  }, [enabled]);
  return groups;
}

type Option = { key: string; label: string; person?: ParticipantSummary; group?: TodoAssignGroup };

const PERSON = "p:";
const GROUP = "g:";

/** Anzeigename einer Gruppe (Standardrollen ohne eigenen Namen übersetzt, wie in der Rollenliste). */
export function groupLabel(group: TodoAssignGroup, tNav: (key: string) => string): string {
  return group.kind === "role" ? roleName({ name: group.name, system_key: group.system_key as RoleRef["system_key"] }, tNav) : group.name ?? "";
}

/**
 * Gewählte Personen um die Personen einer Gruppe ergänzen: nur bekannte und auswählbare, ohne
 * Doppelte, in der Reihenfolge der Gruppe hinter den bisherigen.
 */
export function addGroupMembers(current: string[], group: TodoAssignGroup, isSelectable: (id: string) => boolean): string[] {
  const next = [...current];
  for (const id of group.participant_ids) {
    if (!next.includes(id) && isSelectable(id)) next.push(id);
  }
  return next;
}

export function TodoCreatePeople({ participants, groups, values, onChange, isSelectable, disabled = false, addedGroups, onGroupAdded }: {
  participants: ParticipantSummary[];
  groups: TodoAssignGroup[];
  values: string[];
  onChange: (ids: string[]) => void;
  /** Person wählbar (z. B. am Stichtag Mitglied); schon Gewählte bleiben immer abwählbar */
  isSelectable: (person: ParticipantSummary) => boolean;
  disabled?: boolean;
  /** Namen der eingefügten Gruppen für «8 Personen · aus Gruppe «Leitung»» */
  addedGroups: string[];
  onGroupAdded: (name: string) => void;
}) {
  const t = useTranslations("todosCreate.people");
  const tTodos = useTranslations("todos");
  const tNav = useTranslations("nav");
  const labelId = useId();
  const byId = new Map(participants.map((person) => [person.id, person]));
  const selectableId = (id: string) => {
    const person = byId.get(id);
    return Boolean(person && isSelectable(person));
  };

  const groupOptions: Option[] = groups
    .map((group) => ({ group, count: group.participant_ids.filter(selectableId).length }))
    .filter(({ count }) => count > 0)
    .map(({ group, count }) => ({ key: `${GROUP}${group.kind}:${group.id}`, label: t(group.from_list ? "groupOptionFromList" : "groupOption", { name: groupLabel(group, tNav), count }), group }));
  const personOptions: Option[] = participants.map((person) => ({ key: `${PERSON}${person.id}`, label: person.display_name, person }));
  const options = [...groupOptions, ...personOptions];

  function change(keys: string[]) {
    let next = keys.filter((key) => key.startsWith(PERSON)).map((key) => key.slice(PERSON.length));
    for (const key of keys.filter((item) => item.startsWith(GROUP))) {
      const group = groupOptions.find((option) => option.key === key)?.group;
      if (!group) continue;
      next = addGroupMembers(next, group, selectableId);
      onGroupAdded(groupLabel(group, tNav));
    }
    onChange(next);
  }

  const names = addedGroups.map((name) => t("groupName", { name })).join(", ");
  const summary = values.length > 0
    ? [t("count", { count: values.length }), addedGroups.length === 1 ? t("fromGroup", { names }) : addedGroups.length > 1 ? t("fromGroups", { names }) : null].filter(Boolean).join(" · ")
    : null;

  return (
    <div className="field-stack">
      <span className="field-label" id={labelId}>{tTodos("assignedToLabel")}</span>
      <div className="todo-create-people" role="group" aria-labelledby={labelId}>
        {values.length > 0 ? (
          <ul className="todo-create-chips" aria-label={t("listLabel")}>
            {values.map((id) => {
              const name = byId.get(id)?.display_name ?? id;
              return (
                <li key={id} className="tag-chip todo-create-chip">
                  <span>{name}</span>
                  <button type="button" className="tag-chip-remove" disabled={disabled} aria-label={t("remove", { name })} title={t("remove", { name })}
                    onClick={() => onChange(values.filter((value) => value !== id))}>×</button>
                </li>
              );
            })}
          </ul>
        ) : null}
        <SearchableMultiSelect
          className="todo-create-people-picker"
          options={options}
          getId={(option) => option.key}
          getLabel={(option) => option.label}
          isOptionSelectable={(option) => option.group ? true : option.person ? values.includes(option.person.id) || isSelectable(option.person) : false}
          values={values.map((id) => `${PERSON}${id}`)}
          triggerLabel={groupOptions.length > 0 ? t("placeholder") : t("placeholderPeople")}
          searchPlaceholder={groupOptions.length > 0 ? t("searchPlaceholder") : undefined}
          disabled={disabled}
          triggerProps={{ "aria-label": tTodos("assignedToLabel") }}
          onChange={change}
        />
      </div>
      {summary ? <span className="field-help" data-testid="todo-create-people-summary">{summary}</span> : null}
    </div>
  );
}
