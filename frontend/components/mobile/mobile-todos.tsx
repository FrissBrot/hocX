"use client";

import { CSSProperties, Dispatch, Fragment, SetStateAction, useCallback, useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";

import { CalendarLinkHint } from "@/components/connections/calendar-link-hint";
import { useAllPages, useParticipants } from "@/components/mobile/mobile-data";
import { MobileIcon } from "@/components/mobile/mobile-icons";
import { useMobileSession } from "@/components/mobile/mobile-shell";
import { TodoCreateSheet, TodoDetailSheet, todoDueLabel } from "@/components/mobile/mobile-todo-sheets";
import { MobileCollectiveMembers, MobileCollectiveToggle } from "@/components/mobile/mobile-todo-collective";
import { MobileTodoEventHead } from "@/components/mobile/mobile-todo-event";
import { bundleByEvent, type TodoListEntry } from "@/components/todos/todo-event-group";
import {
  MobileAvatar,
  MobileCheck,
  MobileChip,
  MobileChipDivider,
  MobileChipRow,
  MobileEmpty,
  MobileFab,
  MobilePageHeader,
  MobileSegmented,
} from "@/components/mobile/mobile-ui";
import { daysBetween, isTodoDone, isTodoOverdue, tagColor, todayIso } from "@/components/mobile/mobile-utils";
import { TODO_STATUS } from "@/components/protocol/protocol-editor-shared";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { can } from "@/lib/permissions";
import { useTodoFinesEnabled } from "@/lib/fines";
import { canToggleTodo } from "@/lib/todo-permissions";
import { isCollectiveParent } from "@/components/todos/todo-collective-parts";
import { collectiveDigestChildren, dueInfo, dueSubLabel, isSubmissionCollective } from "@/components/todos/todo-overview-utils";
import { useRunningTodoFines } from "@/components/todos/use-running-todo-fines";
import { TagConfig, useTagConfig } from "@/lib/hooks/use-tag-config";
import type { ParticipantSummary, TodoListItem } from "@/types/api";

type StatusFilter = "open" | "done" | "all";

/** Abhaken/Wiedereröffnen mit "Rückgängig" im Toast - gemeinsam fuer Übersicht und Todo-Liste. */
export function useTodoToggle(setTodos: Dispatch<SetStateAction<TodoListItem[]>>) {
  const t = useTranslations("mobile");
  const tTodos = useTranslations("todos");
  const showToast = useToast();

  const apply = useCallback(
    async (todo: TodoListItem, code: string | null, statusId: number) => {
      setTodos((list) => list.map((item) => (item.id === todo.id ? { ...item, todo_status_code: code, todo_status_id: statusId } : item)));
      try {
        await browserApiFetch(`/api/protocol-todos/${todo.id}`, { method: "PATCH", body: JSON.stringify({ todo_status_id: statusId }) });
        return true;
      } catch (error) {
        setTodos((list) => list.map((item) => (item.id === todo.id ? { ...item, todo_status_code: todo.todo_status_code, todo_status_id: todo.todo_status_id } : item)));
        showToast(error instanceof Error ? error.message : tTodos("statusChangeFailed"), "error");
        return false;
      }
    },
    [setTodos, showToast, tTodos]
  );

  return useCallback(
    async (todo: TodoListItem) => {
      const done = isTodoDone(todo);
      const ok = await apply(todo, done ? "open" : "done", done ? TODO_STATUS.open : TODO_STATUS.done);
      if (ok && !done) {
        showToast(t("todos.completed"), "success", {
          action: { label: t("common.undo"), onClick: () => void apply({ ...todo, todo_status_code: "done", todo_status_id: TODO_STATUS.done }, todo.todo_status_code, todo.todo_status_id) },
        });
      }
    },
    [apply, showToast, t]
  );
}

export function MobileTodoRow({
  todo,
  canEdit,
  tagConfig,
  showMeta = "full",
  fineRunning = false,
  digestOf = null,
  expanded = null,
  onToggle,
  onOpen,
}: {
  todo: TodoListItem;
  canEdit: boolean;
  tagConfig: TagConfig;
  showMeta?: "full" | "compact";
  /** Für diese Pendenz läuft eine Busse (Badge «Busse läuft») */
  fineRunning?: boolean;
  /** Einzeln aufgeführte Person einer Sammelpendenz aus einer Abgabe (1.15): Titel der Sammelpendenz */
  digestOf?: string | null;
  /** Sammelpendenz mit sichtbaren Personen (1.15, s7): aufgeklappt ja/nein, Pfeil statt Abhak-Feld */
  expanded?: boolean | null;
  onToggle: () => void;
  onOpen: () => void;
}) {
  const t = useTranslations("mobile");
  const tTodos = useTranslations("todos");
  const locale = useLocale();
  const done = isTodoDone(todo);
  // Sammelpendenz aus einer Abgabe (1.15): nächste Frist der Personen statt eines eigenen Datums
  const submissionCollective = isSubmissionCollective(todo);
  const collectiveInfo = submissionCollective ? dueInfo(todo, todayIso()) : null;
  const overdue = collectiveInfo ? collectiveInfo.tone === "overdue" : isTodoOverdue(todo);
  const due = collectiveInfo ? (collectiveInfo.next ? dueSubLabel(collectiveInfo, tTodos) : null) : todoDueLabel(todo, locale);
  const firstTag = todo.tags?.[0];
  // Abhaken: Entscheidung zentral in lib/todo-permissions.ts (ohne Session wie bisher canEdit)
  const session = useMobileSession();
  // Sammelpendenz: der Status der Eltern-Pendenz folgt den Personen (kein Abhaken)
  const collective = isCollectiveParent(todo);
  const canToggle = !collective && (session ? canToggleTodo(session, todo) : canEdit);

  return (
    <div className="mobile-todo-row">
      {expanded !== null ? (
        <MobileCollectiveToggle expanded={expanded} task={todo.task} onToggle={onToggle} />
      ) : (
        <MobileCheck checked={done} overdue={overdue} disabled={!canToggle} label={t("todos.toggleDone")} onToggle={onToggle} />
      )}
      <button type="button" className="mobile-todo-row-main" onClick={onOpen}>
        <span className={`mobile-todo-row-title${done ? " mobile-todo-row-title-done" : ""}`}>{todo.task}</span>
        <span className="mobile-todo-row-meta">
          {showMeta === "full" && todo.todo_status_code === "in_progress" ? <span className="mobile-status-pill">{tTodos("statusInProgressLabel")}</span> : null}
          {showMeta === "full" && firstTag ? (
            <span className="mobile-tag-pill" style={{ "--mobile-tag-color": tagColor(firstTag, tagConfig) } as CSSProperties}>
              {todo.tags.length > 1 ? t("todos.tagMore", { tag: firstTag, count: todo.tags.length - 1 }) : firstTag}
            </span>
          ) : null}
          {due ? (
            <span className={`mobile-todo-row-due${overdue ? " mobile-text-danger" : ""}`}>
              {showMeta === "full" ? <MobileIcon name="calendar" size={13} strokeWidth={2.2} /> : null}
              {due}
            </span>
          ) : null}
          {todo.protocol_number ? <span>{todo.protocol_number}</span> : null}
          {collective ? <span className="mobile-status-pill">{tTodos("collective.progress", { done: todo.collective_done ?? 0, total: todo.collective_total ?? 0 })}</span> : null}
          {digestOf ? (
            <span>{tTodos("v2.collectiveChildSource", { title: digestOf })}</span>
          ) : todo.parent_id ? (
            <span>{tTodos("collective.childLine", { done: todo.collective_done ?? 0, total: todo.collective_total ?? 0 })}</span>
          ) : null}
          {fineRunning && !done ? <span className="mobile-overdue-pill">{tTodos("fineRunningBadge")}</span> : null}
        </span>
      </button>
      {showMeta === "full" && todo.assigned_participant_name ? (
        <span className="mobile-todo-row-assignee" title={todo.assigned_participant_name}>
          <MobileAvatar name={todo.assigned_participant_name} size="sm" />
        </span>
      ) : null}
    </div>
  );
}

type Group = { key: string; label: string; tone: "danger" | "muted" | "success"; items: TodoListItem[]; entries: TodoListEntry[] };

function sortByDue(list: TodoListItem[]): TodoListItem[] {
  return [...list].sort((a, b) => (a.resolved_due_date ?? "9999").localeCompare(b.resolved_due_date ?? "9999"));
}

export function MobileTodos({
  allTodos,
  myTodos,
  canEdit,
  participants: initialParticipants,
}: {
  allTodos: TodoListItem[] | null;
  myTodos: TodoListItem[];
  canEdit: boolean;
  participants: ParticipantSummary[];
}) {
  const t = useTranslations("mobile");
  const tTodos = useTranslations("todos");
  const searchParams = useSearchParams();
  const session = useMobileSession();
  const { tagConfig } = useTagConfig();
  const [allTodoItems, setTodos] = useAllPages<TodoListItem>("/api/todos", allTodos);
  const [mine] = useAllPages<TodoListItem>("/api/todos/my", myTodos);
  const participants = useParticipants(canEdit, initialParticipants);
  const toggle = useTodoToggle(setTodos);
  const runningFines = useRunningTodoFines(useTodoFinesEnabled());
  const [status, setStatus] = useState<StatusFilter>("open");
  const [onlyMine, setOnlyMine] = useState(false);
  const [tagFilter, setTagFilter] = useState<string | null>(null);
  const [searchOpen, setSearchOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [openId, setOpenId] = useState<string | null>(searchParams.get("todo"));
  const [creating, setCreating] = useState(false);
  // Zugeklappte Termin-Köpfe (1.18; Standard aufgeklappt)
  const [collapsedEvents, setCollapsedEvents] = useState<Set<string>>(() => new Set());
  const toggleEvent = (key: string) =>
    setCollapsedEvents((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  // Aufgeklappte Sammelpendenzen (Design s7)
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());
  const toggleExpanded = (id: string) =>
    setExpandedIds((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  // Ohne «Sitzungen ansehen» gibt es keine Gesamtliste (403): die eigenen Pendenzen ohne Protokoll
  // (Nutzerentscheid 1.12.2)
  const ownOnly = Boolean(session) && !can(session, "meetings.read");
  const todos = ownOnly ? mine : allTodoItems;
  const mineIds = useMemo(() => new Set(mine.map((todo) => todo.id)), [mine]);
  const usedTags = useMemo(() => [...new Set(todos.flatMap((todo) => todo.tags ?? []))].sort((a, b) => a.localeCompare(b)), [todos]);
  const counts = useMemo(
    () => ({ open: todos.filter((todo) => !isTodoDone(todo)).length, done: todos.filter(isTodoDone).length }),
    [todos]
  );

  const groups = useMemo<Group[]>(() => {
    const needle = query.trim().toLowerCase();
    // Sammelpendenz: Kinder unter der Eltern-Pendenz zusammenfassen; «Nur meine» zeigt die eigene Pendenz
    const parentIds = new Set(todos.filter(isCollectiveParent).map((todo) => todo.id));
    const base = todos.filter(
      (todo) =>
        (onlyMine ? mineIds.has(todo.id) : !(todo.parent_id && parentIds.has(todo.parent_id))) &&
        (!tagFilter || (todo.tags ?? []).includes(tagFilter)) &&
        (!needle || todo.task.toLowerCase().includes(needle))
    );
    const open = base.filter((todo) => !isTodoDone(todo));
    const today = todayIso();
    // Sammelpendenz aus einer Abgabe (1.15): bald fällige und überfällige Personen zusätzlich einzeln
    // (nicht bei «Nur meine» - dort steht die eigene Pendenz schon als Zeile)
    const digest = onlyMine
      ? []
      : collectiveDigestChildren(todos, today).filter(
          (todo) => (!tagFilter || (todo.tags ?? []).includes(tagFilter)) && (!needle || todo.task.toLowerCase().includes(needle))
        );
    const dated = [...open, ...digest].filter((todo) => !isSubmissionCollective(todo));
    const result: Group[] = [];
    // Pendenzen desselben Termins unter einem Kopf (1.18, wie am Desktop); Sammelpendenzen und
    // einzeln aufgeführte Personen einer Sammelpendenz behalten ihre eigene Darstellung
    const digestIds = new Set(digest.map((todo) => todo.id));
    const bundleable = (todo: TodoListItem) => !isCollectiveParent(todo) && !digestIds.has(todo.id);
    const push = (key: string, label: string, tone: Group["tone"], items: TodoListItem[]) => {
      if (items.length) {
        const sorted = sortByDue(items);
        result.push({ key, label, tone, items: sorted, entries: bundleByEvent(sorted, today, bundleable) });
      }
    };
    if (status !== "done") {
      push("overdue", t("todos.groupOverdue"), "danger", dated.filter(isTodoOverdue));
      const upcoming = dated.filter((todo) => todo.resolved_due_date && todo.resolved_due_date.slice(0, 10) >= today);
      push("soon", t("todos.groupSoon"), "muted", upcoming.filter((todo) => daysBetween(today, todo.resolved_due_date!) <= 14));
      push("later", t("todos.groupLater"), "muted", upcoming.filter((todo) => daysBetween(today, todo.resolved_due_date!) > 14));
      // Sammelpendenzen aus einer Abgabe bleiben hier (wie «Schliesst mit Abgabe» am Desktop)
      push("undated", t("todos.groupUndated"), "muted", open.filter((todo) => !todo.resolved_due_date || isSubmissionCollective(todo)));
    }
    if (status !== "open") push("done", tTodos("statusDoneLabel"), "success", base.filter(isTodoDone));
    return result;
  }, [todos, onlyMine, mineIds, tagFilter, query, status, t, tTodos]);

  const openTodo = todos.find((todo) => todo.id === openId) ?? null;
  const todoById = useMemo(() => new Map(todos.map((todo) => [todo.id, todo])), [todos]);

  /** Eine Zeile (samt aufgeklappter Sammelpendenz); auch unter einem Termin-Kopf (1.18). */
  function renderRow(todo: TodoListItem) {
    // Einzeln aufgeführte Person einer Sammelpendenz: führt zur Sammelpendenz
    const digestParent = todo.parent_id ? todoById.get(todo.parent_id) ?? null : null;
    const digest = !onlyMine && !!digestParent && isSubmissionCollective(digestParent);
    // Sammelpendenz mit sichtbaren Personen: aufklappbar (Namen nur für wer sie sieht)
    const members = isCollectiveParent(todo) ? todo.collective_members ?? [] : [];
    const expandable = members.length > 0;
    const expanded = expandable && expandedIds.has(todo.id);
    return (
      <Fragment key={todo.id}>
        <MobileTodoRow
          todo={todo}
          canEdit={canEdit}
          tagConfig={tagConfig}
          fineRunning={runningFines.has(todo.id)}
          digestOf={digest ? digestParent!.task : null}
          expanded={expandable ? expanded : null}
          onToggle={() => (expandable ? toggleExpanded(todo.id) : void toggle(todo))}
          onOpen={() => setOpenId(digest ? digestParent!.id : todo.id)}
        />
        {expanded ? (
          <MobileCollectiveMembers
            members={members}
            runningFines={runningFines}
            onOpenMember={(id) => (todoById.has(id) ? () => setOpenId(id) : undefined)}
          />
        ) : null}
      </Fragment>
    );
  }

  return (
    <div className="mobile-page mobile-page-list">
      <MobilePageHeader
        title={t("tabs.todos")}
        searchOpen={searchOpen}
        onToggleSearch={() => {
          setSearchOpen((open) => !open);
          setQuery("");
        }}
        searchValue={query}
        onSearchChange={setQuery}
        searchPlaceholder={t("todos.searchPlaceholder")}
      />
      <div className="mobile-page-inset">
        <CalendarLinkHint kind="todos" mobile />
        <MobileSegmented<StatusFilter>
          ariaLabel={tTodos("statusLabel")}
          value={status}
          onChange={setStatus}
          options={[
            { value: "open", label: tTodos("statusOpenLabel"), count: counts.open },
            { value: "done", label: tTodos("statusDoneLabel"), count: counts.done },
            { value: "all", label: t("common.all") },
          ]}
        />
      </div>
      <MobileChipRow>
        <MobileChip
          active={onlyMine}
          onClick={() => setOnlyMine((value) => !value)}
          leading={session?.user?.display_name ? <MobileAvatar name={session.user.display_name} size="xs" /> : undefined}
        >
          {t("todos.mine")}
        </MobileChip>
        {usedTags.length > 0 ? <MobileChipDivider /> : null}
        {usedTags.length > 0 ? (
          <MobileChip active={tagFilter === null} onClick={() => setTagFilter(null)}>
            {t("common.all")}
          </MobileChip>
        ) : null}
        {usedTags.map((tag) => (
          <MobileChip key={tag} active={tagFilter === tag} onClick={() => setTagFilter((current) => (current === tag ? null : tag))}>
            {tag}
          </MobileChip>
        ))}
      </MobileChipRow>

      {session && !can(session, "meetings.read") ? (
        // Eigene Pendenzen ohne Protokoll; Protokoll-Pendenzen nur mit «Sitzungen ansehen» (1.12.2)
        <p className="mobile-muted-sm mobile-section" data-testid="todos-protocol-permission-hint">{tTodos("noPermissionDescription")}</p>
      ) : null}
      {groups.map((group) => (
        <section key={group.key} className="mobile-list-group">
          <div className="mobile-list-group-header">
            <span className={`mobile-list-group-label mobile-list-group-label-${group.tone}`}>{group.label}</span>
            <span className="mobile-muted-sm">{group.items.length}</span>
          </div>
          <div className="mobile-card mobile-list-card">
            {group.entries.map((entry) => entry.kind === "event" ? (
              <Fragment key={`bundle:${entry.bundle.key}`}>
                <MobileTodoEventHead bundle={entry.bundle} expanded={!collapsedEvents.has(entry.bundle.key)} onToggle={() => toggleEvent(entry.bundle.key)} />
                {!collapsedEvents.has(entry.bundle.key) ? (
                  <div className="todos-own-event-children">{entry.bundle.todos.map((todo) => renderRow(todo))}</div>
                ) : null}
              </Fragment>
            ) : renderRow(entry.todo))}
          </div>
        </section>
      ))}
      {groups.length === 0 ? (
        // Ohne «Entwürfe ansehen» erscheinen Protokoll-Pendenzen erst nach Abschluss (B-5)
        <MobileEmpty title={t("todos.emptyTitle")} hint={!session || can(session, "meetings.read_drafts") ? t("todos.emptyHint") : tTodos("emptyHintAfterClose")} />
      ) : null}

      {canEdit ? <MobileFab label={t("todos.fab")} onClick={() => setCreating(true)} /> : null}

      {openTodo ? (
        <TodoDetailSheet
          todo={openTodo}
          canEdit={canEdit}
          participants={participants}
          tagSuggestions={usedTags}
          tagConfig={tagConfig}
          onClose={() => setOpenId(null)}
          onChange={(next) => setTodos((list) => list.map((item) => (item.id === next.id ? next : item)))}
          onDeleted={(id) => setTodos((list) => list.filter((item) => item.id !== id))}
        />
      ) : null}
      {creating ? (
        <TodoCreateSheet
          participants={participants}
          tagSuggestions={usedTags}
          tagConfig={tagConfig}
          onClose={() => setCreating(false)}
          onCreated={(todo) => {
            setTodos((list) => [todo, ...list]);
            setStatus("open");
          }}
        />
      ) : null}
    </div>
  );
}
