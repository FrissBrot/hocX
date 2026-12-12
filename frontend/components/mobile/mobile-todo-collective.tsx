"use client";

import "@/app/styles/todos-own.css";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { MobileIcon } from "@/components/mobile/mobile-icons";
import { MobileAvatar } from "@/components/mobile/mobile-ui";
import { todayIso } from "@/components/mobile/mobile-utils";
import { Badge } from "@/components/ui/badge";
import { memberDueLabel } from "@/components/todos/todo-overview-utils";
import type { TodoCollectiveMember } from "@/types/api";

/** So viele Personen zeigt die aufgeklappte Sammelpendenz zuerst (Design s7: fünf, dann «Alle N Personen»). */
export const MOBILE_COLLECTIVE_PREVIEW = 5;

const STATUS_VARIANT: Record<string, "success" | "info" | "neutral"> = { done: "success", in_progress: "info" };

/** Offene und überfällige Personen zuerst, Erledigte zuletzt (wie die Abarbeitung). */
function sortMembers(members: TodoCollectiveMember[]): TodoCollectiveMember[] {
  const rank = (member: TodoCollectiveMember) => (member.todo_status_code === "done" || member.todo_status_code === "cancelled" ? 1 : 0);
  return [...members].sort((a, b) => rank(a) - rank(b) || (a.due ?? "9999").localeCompare(b.due ?? "9999") || (a.name ?? "").localeCompare(b.name ?? ""));
}

/**
 * Personen einer Sammelpendenz in der mobilen Liste (Design «Pendenzen neu» s7): aufgeklappt unter der
 * Zeile, zuerst fünf, dann «Alle N Personen». Namen sieht nur, wer die Sammelpendenz sieht
 * (`collective_members` liefert das Backend nur dann); eine Person öffnet ihre eigene Pendenz.
 */
export function MobileCollectiveMembers({
  members,
  runningFines,
  onOpenMember,
}: {
  members: TodoCollectiveMember[];
  runningFines: Set<string>;
  /** Pendenz der Person öffnen; ohne (nicht geladen): Zeile nur lesend */
  onOpenMember: (todoId: string) => (() => void) | undefined;
}) {
  const tTodos = useTranslations("todos");
  const tOwn = useTranslations("todosOwn");
  const [showAll, setShowAll] = useState(false);
  const today = todayIso();
  const sorted = sortMembers(members);
  const visible = showAll ? sorted : sorted.slice(0, MOBILE_COLLECTIVE_PREVIEW);

  return (
    <ul className="todos-own-members" aria-label={tTodos("collective.peopleLabel")}>
      {visible.map((member) => {
        const name = member.name || tTodos("nobodyLabel");
        const code = member.todo_status_code ?? "open";
        const closed = code === "done" || code === "cancelled";
        const due = closed ? null : memberDueLabel(member.due, today, tTodos);
        const open = onOpenMember(member.todo_id);
        const content = (
          <>
            <MobileAvatar name={name} size="sm" />
            <span className="todos-own-member-name">{name}</span>
            <span className="todos-own-member-meta">
              <Badge variant={STATUS_VARIANT[code] ?? "neutral"} dot={code === "in_progress"}>
                {code === "done" ? tTodos("statusDoneLabel") : code === "in_progress" ? tTodos("statusInProgressLabel") : code === "cancelled" ? tTodos("collective.statusCancelled") : tTodos("statusOpenLabel")}
              </Badge>
              {due ? <small className={due.tone === "overdue" ? "mobile-text-danger" : "mobile-muted-sm"}>{due.label}</small> : null}
              {!closed && runningFines.has(member.todo_id) ? <span className="mobile-overdue-pill">{tTodos("fineRunningBadge")}</span> : null}
            </span>
          </>
        );
        return (
          <li key={member.todo_id}>
            {open ? <button type="button" className="todos-own-member" onClick={open}>{content}</button> : <div className="todos-own-member">{content}</div>}
          </li>
        );
      })}
      {members.length > MOBILE_COLLECTIVE_PREVIEW ? (
        <li className="todos-own-members-more">
          <button type="button" className="button-ghost" aria-expanded={showAll} onClick={() => setShowAll((value) => !value)}>
            {showAll ? tOwn("fewerPeople") : tOwn("allPeople", { count: members.length })}
          </button>
        </li>
      ) : null}
    </ul>
  );
}

/** Pfeil zum Auf- und Zuklappen links in der Zeile (anstelle des Abhak-Felds, Design s7). */
export function MobileCollectiveToggle({ expanded, task, onToggle }: { expanded: boolean; task: string; onToggle: () => void }) {
  const tTodos = useTranslations("todos");
  const label = expanded ? tTodos("collective.hidePeople", { task }) : tTodos("collective.showPeople", { task });
  return (
    <button type="button" className={`todos-own-expand${expanded ? " todos-own-expand-open" : ""}`} aria-expanded={expanded} aria-label={label} title={label} onClick={onToggle}>
      <MobileIcon name="chevronRight" size={16} strokeWidth={2.2} />
    </button>
  );
}
