"use client";

import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { DataTable } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { StatusBanner } from "@/components/ui/status-banner";
import { FilterTabOption, FilterTabs } from "@/components/ui/filter-tabs";
import { SearchInput } from "@/components/ui/search-input";
import { DocumentExportButton } from "@/components/documents/export-dialog";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { TODO_STATUS } from "@/components/protocol/protocol-editor-shared";
import { isTodoDone, todayIso } from "@/components/mobile/mobile-utils";
import { browserApiFetch } from "@/lib/api/client";
import { useToast } from "@/contexts/toast-context";
import { useInfiniteScroll } from "@/lib/hooks/use-infinite-scroll";
import { useTagConfig } from "@/lib/hooks/use-tag-config";
import { canToggleTodo, isOwnTodo, type TodoToggleSession } from "@/lib/todo-permissions";
import { can } from "@/lib/permissions";
import { Badge } from "@/components/ui/badge";
import { useRunningTodoFines } from "@/components/todos/use-running-todo-fines";
import { useTodoFinesEnabled } from "@/lib/fines";
import {
  TodoAssigneeStack,
  TodoAvatar,
  TodoCheckbox,
  TodoDigestMark,
  TodoMemberStatusBadge,
  TodoTagChips,
  ViewBoardIcon,
  ViewCalendarIcon,
  ViewListIcon,
} from "@/components/todos/todo-overview-parts";
import { isCollectiveParent, TodoCollectiveProgress } from "@/components/todos/todo-collective-parts";
import {
  addDaysIso,
  collectiveDeviation,
  collectiveDigestChildren,
  dueInfo,
  dueMainLabel,
  dueSubLabel,
  groupTodos,
  isSubmissionCollective,
  memberDueLabel,
  reassignedIds,
  SOON_DAYS,
  todoAssignees,
  todoSourceLabel,
  type TodoAssignee,
  type TodoGroupKey,
} from "@/components/todos/todo-overview-utils";
import { formatDate, formatTimestampDate } from "@/lib/utils/format";
import { bundleByEvent, toggledSet } from "@/components/todos/todo-event-group";
import { TodoEventBundleRow } from "@/components/todos/todo-event-parts";
import { TodoListSkeleton } from "@/components/todos/todo-list-skeleton";
import { markTodoDone, TodoDropHint, TodoUploadedNote, TodoUploadMark, TodoUploadSourceLink, useTodoRowUpload } from "@/components/todos/todo-row-upload";
import { ParticipantSummary, TodoBlock, TodoListItem } from "@/types/api";
import { markInboxSubjectSeen } from "@/lib/inbox/inbox-store";

// Erst beim Oeffnen laden: das Bearbeiten-Modal zieht den TipTap-Editor mit.
const TodoEditModal = dynamic(() => import("@/components/todos/todo-edit-modal").then((m) => m.TodoEditModal), {
  ssr: false,
});
// Wie das Bearbeiten-Modal erst beim Oeffnen laden (TipTap-Editor fuer Notizen).
const TodoCreateModal = dynamic(() => import("@/components/todos/todo-create-modal").then((m) => m.TodoCreateModal), {
  ssr: false,
});
// Sammelpendenz (1.14): eigener Dialog mit Personenliste, ebenfalls erst beim Öffnen laden
const TodoCollectiveModal = dynamic(() => import("@/components/todos/todo-collective").then((m) => m.TodoCollectiveModal), {
  ssr: false,
});

// Kalender-Ansicht (1.15): erst bei Wahl laden, schlichtes import() statt next/dynamic
type CalendarViewComponent = typeof import("@/components/todos/todo-calendar-view").TodoCalendarView;
// Board (1.18) ebenso erst bei Wahl laden: hält das Bundle von /todos und /my-tasks (ohne Board) klein
type BoardViewComponent = typeof import("@/components/todos/todo-board").TodoBoard;

const PAGE_SIZE = 100;

type ViewMode = "list" | "board" | "calendar";

type Props = {
  allTodos: TodoListItem[] | null;
  myTodos: TodoListItem[];
  /** Sitzung für die Rechte-Entscheidung beim Abhaken (lib/todo-permissions.ts::canToggleTodo). */
  session: TodoToggleSession;
  canEdit?: boolean;
  todoBlocks?: TodoBlock[];
  participants?: ParticipantSummary[];
  /** «Meine Aufgaben» (/my-tasks): nur eigene Pendenzen, nach Fälligkeit, mit Link auf die ganze Liste. */
  personal?: boolean;
};

export function TodoListView({ allTodos, myTodos, session, canEdit = true, todoBlocks = [], participants = [], personal = false }: Props) {
  const t = useTranslations("todos");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const today = useMemo(() => todayIso(), []);
  const { tagConfig } = useTagConfig();
  const router = useRouter();
  const [scope, setScope] = useState<"all" | "my">(allTodos !== null ? "all" : "my");
  const [statusFilter, setStatusFilter] = useState<"open" | "done" | "all">("open");
  const [tagFilter, setTagFilter] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [view, setView] = useState<ViewMode>("list");
  const [CalendarView, setCalendarView] = useState<CalendarViewComponent | null>(null);
  const [BoardView, setBoardView] = useState<BoardViewComponent | null>(null);
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  // Pendenzen-Bussen (Zusatzmodul, Bussen-System eingeschaltet): Busse im Todo-Popup und laufende Bussen
  const finesEnabled = useTodoFinesEnabled();
  const runningFines = useRunningTodoFines(finesEnabled);
  const [todos, setTodos] = useState<{ all: TodoListItem[]; my: TodoListItem[] }>({
    all: allTodos ?? [],
    my: myTodos,
  });
  const [hasMoreAll, setHasMoreAll] = useState((allTodos?.length ?? 0) === PAGE_SIZE);
  const [hasMoreMy, setHasMoreMy] = useState(myTodos.length === PAGE_SIZE);
  const [isLoadingMore, setIsLoadingMore] = useState(false);

  const [showCreate, setShowCreate] = useState(false);
  const [editTodoId, setEditTodoId] = useState<string | null>(null);
  const editingTodo = editTodoId != null ? [...todos.all, ...todos.my].find((t) => t.id === editTodoId) ?? null : null;
  // Link aus einer Benachrichtigung (/todos?todo=<id>): Pendenz öffnen; wer sie nicht bearbeiten
  // kann, hat sie damit trotzdem angesehen (1.11)
  useEffect(() => {
    const requested = new URLSearchParams(window.location.search).get("todo");
    if (!requested) return;
    const target = [...todos.all, ...todos.my].find((todo) => todo.id === requested);
    if (target && (canEdit || (!isCollectiveParent(target) && canToggleTodo(session, target)))) setEditTodoId(requested);
    else markInboxSubjectSeen("todo", requested);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const scopeTodos = scope === "all" ? todos.all : todos.my;
  const hasMore = scope === "all" ? hasMoreAll : hasMoreMy;
  // Sammelpendenz: Kinder, deren Eltern-Pendenz in der Liste steht, erscheinen unter ihr statt als
  // eigene Zeilen (sonst stünde «Erste-Hilfe-Kurs» achtmal da). Wer nur sein Kind sieht, bekommt es
  // als normale Zeile mit «Teil einer Sammelpendenz · x von y».
  const activeTodos = useMemo(() => {
    const parentIds = new Set(scopeTodos.filter(isCollectiveParent).map((todo) => todo.id));
    return scopeTodos.filter((todo) => !todo.parent_id || !parentIds.has(todo.parent_id));
  }, [scopeTodos]);
  // Sammelpendenz aus einer Abgabe (1.15): bald fällige und überfällige Personen stehen zusätzlich
  // einzeln in «Überfällig»/«Nächste 14 Tage» und führen zur Sammelpendenz. Nur in «Alle»: in
  // «Meine» stehen die eigenen Kinder schon als normale Zeilen.
  const digestTodos = useMemo(() => (scope === "all" ? collectiveDigestChildren(scopeTodos, today) : []), [scope, scopeTodos, today]);
  const digestIds = useMemo(() => new Set(digestTodos.map((todo) => todo.id)), [digestTodos]);
  const todoById = useMemo(() => new Map(scopeTodos.map((todo) => [todo.id, todo])), [scopeTodos]);
  // Board je Person: die Pendenz jeder Person (Kinder) statt der Eltern-Pendenz ohne eigene Person
  const boardTodos = useMemo(() => scopeTodos.filter((todo) => !isCollectiveParent(todo)), [scopeTodos]);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const toggleExpanded = (id: string) => setExpanded((current) => toggledSet(current, id));

  useEffect(() => {
    if (view === "list" || (view === "calendar" ? CalendarView : BoardView)) return;
    let cancelled = false;
    (view === "calendar"
      ? import("@/components/todos/todo-calendar-view").then((module) => {
        if (!cancelled) setCalendarView(() => module.TodoCalendarView);
      })
      : import("@/components/todos/todo-board").then((module) => {
        if (!cancelled) setBoardView(() => module.TodoBoard);
      }))
      .catch(() => {
        if (cancelled) return;
        showToast(t(view === "calendar" ? "v2.calendarLoadFailed" : "v2.viewLoadFailed"), "error");
        setView("list");
      });
    return () => {
      cancelled = true;
    };
  }, [view, CalendarView, BoardView, showToast, t]);

  const canToggle = useCallback((todo: TodoListItem) => canToggleTodo(session, todo), [session]);
  // Öffnen: mit «Pendenzen bearbeiten» jede, sonst die eigene (Status und «Meine Notizen»,
  // Nutzerentscheid 9.12.2026) - nie die Sammelpendenz selbst (sie hat keine Person)
  const canOpen = useCallback((todo: TodoListItem) => canEdit || (!isCollectiveParent(todo) && canToggleTodo(session, todo)), [canEdit, session]);

  const nameById = useMemo(() => new Map(participants.map((person) => [person.id, person.display_name])), [participants]);

  // «Datei hochladen» in der Zeile (1.17): Knopf, Link und Ziehen auf die Zeile
  const markDone = useCallback((todoId: string) => {
    const sync = (list: TodoListItem[]) => list.map((item) => (item.id === todoId ? markTodoDone(item) : item));
    setTodos((prev) => ({ all: sync(prev.all), my: sync(prev.my) }));
  }, []);
  const rowUpload = useTodoRowUpload(markDone);

  async function loadMore() {
    setIsLoadingMore(true);
    try {
      if (scope === "all") {
        const next = await browserApiFetch<TodoListItem[]>(`/api/todos?skip=${todos.all.length}&limit=${PAGE_SIZE}`);
        setTodos((cur) => ({ ...cur, all: [...cur.all, ...next] }));
        setHasMoreAll(next.length === PAGE_SIZE);
      } else {
        const next = await browserApiFetch<TodoListItem[]>(`/api/todos/my?skip=${todos.my.length}&limit=${PAGE_SIZE}`);
        setTodos((cur) => ({ ...cur, my: [...cur.my, ...next] }));
        setHasMoreMy(next.length === PAGE_SIZE);
      }
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("loadMoreFailed"), "error");
    } finally {
      setIsLoadingMore(false);
    }
  }

  const loadMoreSentinelRef = useInfiniteScroll({
    hasMore,
    isLoading: isLoadingMore,
    onLoadMore: () => void loadMore(),
  });

  const allTags = useMemo(() => {
    const set = new Set<string>();
    activeTodos.forEach((t) => (t.tags ?? []).forEach((tag) => set.add(tag)));
    return Array.from(set).sort();
  }, [activeTodos]);

  const allTagSuggestions = useMemo(() => {
    const set = new Set<string>();
    [...todos.all, ...todos.my].forEach((t) => (t.tags ?? []).forEach((tag) => set.add(tag)));
    return Array.from(set).sort();
  }, [todos]);

  // Suche und Tag gelten für Liste, Board und Kalender; der Status nur für Liste und Board.
  const matchesSearchAndTag = useCallback(
    (list: TodoListItem[]) => {
      const q = search.trim().toLowerCase();
      return list.filter((t) => {
        const matchSearch =
          !q ||
          t.task.toLowerCase().includes(q) ||
          (t.protocol_number ?? "").toLowerCase().includes(q) ||
          (t.protocol_title ?? "").toLowerCase().includes(q) ||
          (t.assigned_participant_name ?? "").toLowerCase().includes(q);
        const matchTag = tagFilter === null || (t.tags ?? []).includes(tagFilter);
        return matchSearch && matchTag;
      });
    },
    [search, tagFilter]
  );
  const searched = useMemo(() => matchesSearchAndTag(activeTodos), [activeTodos, matchesSearchAndTag]);
  const digestFiltered = useMemo(
    () => (statusFilter === "done" ? [] : matchesSearchAndTag(digestTodos)),
    [digestTodos, matchesSearchAndTag, statusFilter]
  );

  const filtered = useMemo(
    () =>
      searched.filter((t) => {
        if (statusFilter === "all") return true;
        // Eben per Ziehen hochgeladen: bleibt als erledigt mit «… hochgeladen» stehen (Design, 1.17)
        if (statusFilter === "open" && rowUpload.uploaded[t.id]) return true;
        return statusFilter === "open" ? !isTodoDone(t) : isTodoDone(t);
      }),
    [searched, statusFilter, rowUpload.uploaded]
  );

  // Pendenzen desselben Termins je Fälligkeitsgruppe unter einem Termin-Kopf (1.18, todo-event-group.ts);
  // Sammelpendenzen und einzeln aufgeführte Personen einer Sammelpendenz bleiben eigene Zeilen
  const groups = useMemo(
    () => groupTodos([...filtered, ...digestFiltered], today).map((group) => ({
      ...group,
      entries: bundleByEvent(group.items, (todo) => !isCollectiveParent(todo) && !digestIds.has(todo.id)),
    })),
    [filtered, digestFiltered, today, digestIds]
  );
  // Termin-Köpfe sind aufgeklappt; zugeklappte merken (Schlüssel = Termin)
  const [collapsedEvents, setCollapsedEvents] = useState<Set<string>>(new Set());
  const toggleEventCollapsed = (key: string) => setCollapsedEvents((current) => toggledSet(current, key));
  const boardFiltered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return boardTodos.filter((t) => {
      const matchSearch = !q || t.task.toLowerCase().includes(q) || (t.assigned_participant_name ?? "").toLowerCase().includes(q);
      const matchTag = tagFilter === null || (t.tags ?? []).includes(tagFilter);
      const matchStatus = statusFilter === "all" || (statusFilter === "open" ? !isTodoDone(t) : isTodoDone(t));
      return matchSearch && matchTag && matchStatus;
    });
  }, [boardTodos, search, tagFilter, statusFilter]);

  const counts = useMemo(() => {
    const c = { open: 0, done: 0, overdue: 0 };
    activeTodos.forEach((t) => {
      if (isTodoDone(t)) c.done++;
      else {
        c.open++;
        if (dueInfo(t, today).tone === "overdue") c.overdue++;
      }
    });
    return c;
  }, [activeTodos, today]);

  function applyToTodo(id: string, patch: Partial<TodoListItem>) {
    setTodos((prev) => ({
      all: prev.all.map((item) => (item.id === id ? { ...item, ...patch } : item)),
      my: prev.my.map((item) => (item.id === id ? { ...item, ...patch } : item)),
    }));
  }

  // Abhaken optimistisch; schlägt das Speichern fehl, springt der Status zurück und der Toast bietet
  // «Erneut versuchen» an (Design s1, Zustand «Fehler»).
  async function cycleStatus(todo: TodoListItem) {
    const isDone = isTodoDone(todo);
    const next = isDone ? "open" : "done";
    // Gemeinsame Status-IDs statt Zahlen-Literalen (TODO_STATUS, protocol-editor-shared)
    const nextId = next === "open" ? TODO_STATUS.open : TODO_STATUS.done;
    const previous: Partial<TodoListItem> = { todo_status_id: todo.todo_status_id, todo_status_code: todo.todo_status_code };
    setBusy((b) => ({ ...b, [todo.id]: true }));
    applyToTodo(todo.id, { todo_status_id: nextId, todo_status_code: next });
    try {
      await browserApiFetch(`/api/protocol-todos/${todo.id}`, {
        method: "PATCH",
        body: JSON.stringify({ todo_status_id: nextId }),
      });
    } catch (error) {
      applyToTodo(todo.id, previous);
      const reason = error instanceof Error && error.message ? error.message : t("statusChangeFailed");
      showToast(t("v2.statusSaveFailed", { task: todo.task, done: isDone ? "true" : "false", reason }), "error", {
        action: { label: tCommon("retry"), onClick: () => void cycleStatus(todo) },
      });
    } finally {
      setBusy((b) => ({ ...b, [todo.id]: false }));
    }
  }

  /** Board: Person tauschen über den normalen Update-Weg (assigned_participant_ids). Optimistisch,
   * bei einem Fehler wird der vorherige Stand zurückgesetzt und der Fehler als Toast gezeigt. */
  async function reassign(todo: TodoListItem, fromId: string | null, to: TodoAssignee | null): Promise<boolean> {
    const before = todoAssignees(todo, nameById);
    const ids = reassignedIds(before.map((person) => person.id), fromId, to?.id ?? null);
    const nameFor = new Map(before.map((person) => [person.id, person.name]));
    if (to) nameFor.set(to.id, to.name);
    const names = ids.map((id) => nameFor.get(id) ?? nameById.get(id) ?? "?");
    const previous: Partial<TodoListItem> = {
      assigned_participant_ids: todo.assigned_participant_ids,
      assigned_participant_id: todo.assigned_participant_id,
      assigned_participant_name: todo.assigned_participant_name,
      assigned_participant_names: todo.assigned_participant_names,
    };
    applyToTodo(todo.id, {
      assigned_participant_ids: ids,
      assigned_participant_id: ids[0] ?? null,
      assigned_participant_name: names.join(", ") || null,
      assigned_participant_names: names,
    });
    try {
      await browserApiFetch(`/api/protocol-todos/${todo.id}`, {
        method: "PATCH",
        body: JSON.stringify({ assigned_participant_ids: ids }),
      });
      return true;
    } catch (error) {
      applyToTodo(todo.id, previous);
      showToast(error instanceof Error ? error.message : t("v2.reassignFailed"), "error");
      return false;
    }
  }

  const showEmptyState = filtered.length === 0 && !hasMore && statusFilter === "open" && !search.trim() && tagFilter === null;
  // Filterleiste nur ausblenden, wenn es in keinem Scope Todos gibt – sonst sitzt man
  // nach einem Wechsel auf das leere „Meine" fest, weil der Scope-Umschalter mit verschwindet.
  const hasNoTodos =
    showEmptyState && todos.all.length === 0 && todos.my.length === 0 && !hasMoreAll && !hasMoreMy;

  const scopeOptions: FilterTabOption<"all" | "my">[] = [
    { value: "all", label: t("scopeAll") },
    { value: "my", label: t("scopeMine") },
  ];

  // Umschalter Liste | Board | Kalender (1.15); «Meine Aufgaben» ohne Board (Personen-Spalten)
  const viewOptions: FilterTabOption<ViewMode>[] = [
    { value: "list", label: t("v2.viewList"), icon: <ViewListIcon /> },
    ...(personal ? [] : [{ value: "board" as const, label: t("v2.viewBoard"), icon: <ViewBoardIcon /> }]),
    { value: "calendar", label: t("v2.viewCalendar"), icon: <ViewCalendarIcon /> },
  ];

  function groupHint(key: TodoGroupKey, items: TodoListItem[]): string {
    if (key === "soon") return t("v2.groupSoonHint", { date: formatDate(addDaysIso(today, SOON_DAYS)) });
    if (key === "submission") return t("v2.groupSubmissionHint");
    if (key === "session") {
      const first = items.find((item) => item.due_session_title || item.resolved_due_date) ?? items[0];
      const title = first?.due_session_title || t("v2.dueNextSession");
      return first?.resolved_due_date
        ? t("v2.groupSessionHint", { title, date: formatDate(first.resolved_due_date) })
        : t("v2.groupSessionHintNoDate", { title });
    }
    return "";
  }

  const groupLabels: Record<TodoGroupKey, string> = {
    overdue: t("v2.groupOverdue"),
    soon: t("v2.groupSoon", { count: SOON_DAYS }),
    later: t("v2.groupLater"),
    session: t("v2.groupSession"),
    submission: t("v2.groupSubmission"),
    none: t("v2.groupNone"),
    done: t("v2.groupDone"),
  };

  /** Eine Pendenzen-Zeile (samt aufgeklappter Sammelpendenz); `nested`: unter einem Termin-Kopf,
   *  `lastChild`: letzte Pendenz der Termin-Gruppe (Führungslinie endet auf halber Höhe) (1.18). */
  function renderTodo(todo: TodoListItem, nested = false, lastChild = false) {
    const isDone = isTodoDone(todo);
    const info = dueInfo(todo, today);
    const sub = dueSubLabel(info, t);
    const collective = isCollectiveParent(todo);
    const members = todo.collective_members ?? [];
    const isExpanded = collective && expanded.has(todo.id);
    // Sammelpendenz aus einer Abgabe: Personen «eingereicht», sonst «erledigt»
    const submissionParent = collective && (isSubmissionCollective(todo) || !!todo.collective_with_submission);
    // Eingesammelte Sammelpendenz mit gemeinsamer Frist: abweichende Frist einer Person («· Rahel bis 28.02.»)
    const deviation = collective && !isDone && info.kind === "date" ? collectiveDeviation(todo, info.date) : null;
    // Einzeln aufgeführte Person einer Sammelpendenz aus einer Abgabe: führt zur Sammelpendenz
    const digestParent = digestIds.has(todo.id) && todo.parent_id ? todoById.get(todo.parent_id) ?? null : null;
    const openTarget = digestParent ?? todo;
    const openable = canOpen(openTarget);
    // «Datei hochladen» direkt in der Zeile (s6, 1.17): eigene offene Pendenz mit Abgabe; Knopf und
    // Link öffnen den Dialog mit der Ablage, Ziehen auf die Zeile lädt direkt hoch
    const canUpload = !isDone && !collective && !!todo.submission_assignment_id && openable
      && (personal || (can(session, "todos.complete_own") && isOwnTodo(session, todo)));
    const openUpload = () => setEditTodoId(todo.id);
    const dropping = rowUpload.dropId === todo.id || rowUpload.uploadingId === todo.id;
    const uploadedName = rowUpload.uploaded[todo.id];
    return (
      <Fragment key={todo.id}>
      <tr
        className={`todo-v2-row${nested ? " todo-event-child-row" : ""}${nested && lastChild ? " todo-event-child-row-last" : ""}${isDone ? " table-row-done" : ""}${openable ? " table-row-clickable" : ""}${digestParent ? " todo-v2-row-digest" : ""}${collective ? " todo-v2-row-collective" : ""}${dropping ? " todo-v2-row-drop" : ""}`}
        onClick={() => openable && setEditTodoId(openTarget.id)} // a11y-ok: Maus-Abkürzung, Tastatur über table-row-link (Titel)
        {...rowUpload.rowDropProps(todo.id, canUpload)} // a11y-ok: Ziehen ist Abkürzung, Tastatur über den Knopf «Datei hochladen»
      >
        <td className="todo-v2-check-cell">
          {collective ? (
            // Status folgt den Personen: kein Abhaken, dafür auf- und zuklappen
            <button
              type="button"
              className="todo-collective-expand"
              aria-expanded={isExpanded}
              aria-label={isExpanded ? t("collective.hidePeople", { task: todo.task }) : t("collective.showPeople", { task: todo.task })}
              title={isExpanded ? t("collective.hidePeople", { task: todo.task }) : t("collective.showPeople", { task: todo.task })}
              onClick={(event) => {
                event.stopPropagation();
                toggleExpanded(todo.id);
              }}
            >
              <span className={`todo-collective-chevron${isExpanded ? " todo-collective-chevron-open" : ""}`} aria-hidden="true">›</span>
            </button>
          ) : canUpload ? (
            // Upload ersetzt Abhak-Feld bzw. Zeichen: gleicher Ort, «hier erledigen» (1.17)
            <TodoUploadMark task={todo.task} onOpen={openUpload} />
          ) : digestParent ? (
            // Person einer Sammelpendenz: erledigt sich mit der Datei, kein Abhak-Feld (s1)
            <TodoDigestMark label={t("v2.digestMark")} />
          ) : (
            <TodoCheckbox todo={todo} allowed={canToggle(todo)} busy={busy[todo.id]} onToggle={(item) => void cycleStatus(item)} />
          )}
        </td>
        <td className="todo-v2-task-cell">
          <div className="todo-v2-task-line">
            {openable ? (
              // Tastatur: der Titel ist der Knopf zum Bearbeiten (die ganze Zeile bleibt für die Maus klickbar)
              <button
                type="button"
                className="table-row-link todo-v2-task"
                onClick={(event) => {
                  event.stopPropagation();
                  setEditTodoId(openTarget.id);
                }}
              >
                {todo.task}
              </button>
            ) : (
              <span className="todo-v2-task">{todo.task}</span>
            )}
            <TodoTagChips tags={todo.tags ?? []} tagConfig={tagConfig} />
            {!isDone && runningFines.has(todo.id) ? <Badge variant="danger">{t("fineRunningBadge")}</Badge> : null}
          </div>
          <div className="todo-v2-source">
            {digestParent ? (
              <>
                <span className="todo-collective-source">{t("v2.collectiveChildSource", { title: digestParent.task })}</span>
                {" · "}
                {canUpload ? <TodoUploadSourceLink task={todo.task} onOpen={openUpload} /> : t("v2.closesWithFile")}
              </>
            ) : (
              <>
                {collective ? <span className="todo-collective-source">{t("collective.sourceLine")} · </span> : null}
                {todo.parent_id && !collective ? (
                  <span className="todo-collective-source">
                    {t("collective.childLine", { done: todo.collective_done ?? 0, total: todo.collective_total ?? 0 })} ·{" "}
                  </span>
                ) : null}
                {todoSourceLabel(todo, t)}
                {canUpload ? (
                  <> · <TodoUploadSourceLink task={todo.task} onOpen={openUpload} /></>
                ) : uploadedName ? (
                  <> · <TodoUploadedNote name={uploadedName} /></>
                ) : !isDone && todo.submission_assignment_id && info.kind !== "submission" ? (
                  // Abgabe-Pendenz MIT Datum: steht nach Datum einsortiert, «Fällig» zeigt nur das Datum.
                  // Ohne Datum sagt es schon die Gruppe «Schliesst mit Abgabe» und «Mit Abgabe» unter Fällig.
                  <span className="todo-v2-source-auto"> · {todo.parent_id ? t("v2.closesWithFile") : t("autoClosedShort")}</span>
                ) : null}
              </>
            )}
          </div>
          {dropping ? <TodoDropHint uploading={rowUpload.uploadingId === todo.id} /> : null}
        </td>
        {personal ? null : (
          <td className="todo-v2-assigned-cell">
            {collective ? (
              <span className="todo-collective-assigned">
                <span className="todo-v2-avatar-stack">
                  {members.slice(0, 5).map((member) => (
                    <TodoAvatar key={member.todo_id} person={member.participant_id ? { id: member.participant_id, name: member.name ?? "?" } : null} />
                  ))}
                  {members.length > 5 ? <span className="participant-avatar todo-v2-avatar todo-v2-avatar-md todo-collective-more" aria-hidden="true">+{members.length - 5}</span> : null} {/* i18n-ok: Zahl */}
                </span>
                <TodoCollectiveProgress done={todo.collective_done ?? 0} total={todo.collective_total ?? members.length} />
              </span>
            ) : (
              <TodoAssigneeStack assignees={todoAssignees(todo, nameById)} />
            )}
          </td>
        )}
        <td className="todo-v2-due-cell">
          <span className={`todo-v2-due-main todo-v2-tone-${info.tone}`}>{dueMainLabel(info, t)}</span>
          {sub || deviation ? (
            <span className={`todo-v2-due-sub todo-v2-tone-${info.tone}`}>
              {sub}
              {sub && deviation ? " · " : null}
              {deviation ? t("v2.collectiveDeviation", { name: deviation.name, date: formatDate(deviation.date).slice(0, 6), more: deviation.more }) : null}
            </span>
          ) : null}
        </td>
      </tr>
      {isExpanded ? members.map((member) => {
        const open = member.todo_status_code === "open" || member.todo_status_code === "in_progress" || !member.todo_status_code;
        // Frist der Person (bei einer Abgabe die ihres Abgabefelds) bzw. «seit N Tagen überfällig»
        const memberDue = open ? memberDueLabel(member.due, today, t) : null;
        // «Meine Aufgaben» hat keine Spalte «Zugewiesen»: Status neben dem Namen
        const badges = (
          <span className="todo-collective-member-badges">
            <TodoMemberStatusBadge code={member.todo_status_code} />
            {open && runningFines.has(member.todo_id) ? <Badge variant="danger">{t("fineRunningBadge")}</Badge> : null}
          </span>
        );
        return (
          <tr key={member.todo_id} className="todo-collective-member-row">
            <td />
            <td>
              <span className="todo-collective-member-name">
                <TodoAvatar person={member.participant_id ? { id: member.participant_id, name: member.name ?? "?" } : null} size="sm" />
                {member.name ?? "?"}
              </span>
              {member.element_label || member.occasion_title ? <span className="todo-v2-due-sub todo-collective-member-label">{member.element_label ?? member.occasion_title}</span> : null}
              {personal ? badges : null}
            </td>
            {personal ? null : <td>{badges}</td>}
            <td>
              {member.todo_status_code === "done" && member.completed_at ? (
                <span className="todo-v2-due-sub">
                  {submissionParent
                    ? t("v2.memberSubmittedOn", { date: formatTimestampDate(member.completed_at).slice(0, 6) })
                    : t("v2.memberDoneOn", { date: formatTimestampDate(member.completed_at).slice(0, 6) })}
                </span>
              ) : null}
              {memberDue ? <span className={`todo-v2-due-sub todo-v2-tone-${memberDue.tone}`}>{memberDue.label}</span> : null}
            </td>
          </tr>
        );
      }) : null}
      </Fragment>
    );
  }

  return (
    <div className="grid todos-overview">
      <div className="page-header todo-v2-header">
        <div>
          <h1 className="page-title">{personal ? t("personal.pageTitle") : t("pageTitle")}</h1>
          <p className="muted todo-v2-summary">
            {t("v2.summaryOpen", { count: counts.open })}
            {counts.overdue > 0 ? (
              <>
                {" · "}
                <span className="todo-v2-summary-overdue">{t("v2.summaryOverdue", { count: counts.overdue })}</span>
              </>
            ) : null}
          </p>
        </div>
        <div className="table-toolbar-actions todo-v2-actions">
          <FilterTabs options={viewOptions} value={view} onChange={setView} ariaLabel={t("v2.viewLabel")} />
          <DocumentExportButton
            className="button-secondary"
            label={t("exportButton")}
            context={{ documentType: "todos", params: { status: statusFilter, ...(tagFilter ? { tag: tagFilter } : {}) } }}
          />
          {canEdit && !showEmptyState && (
            <button type="button" className="button-primary" data-help-id="todos.create" onClick={() => setShowCreate(true)}>
              {t("addTodoButton")}
            </button>
          )}
        </div>
      </div>

      {hasNoTodos && personal ? (
        // Ohne eigene Pendenzen bleibt auf «Meine Aufgaben» der Schalter, sonst führt kein Weg zu «Alle».
        <div className="list-filter-row todo-v2-filters">
          <div className="table-toolbar-actions">
            <FilterTabs options={scopeOptions} value="my" onChange={(value) => value === "all" && router.push("/todos")} />
          </div>
        </div>
      ) : null}
      {hasNoTodos ? null : (
      <div className="list-filter-row todo-v2-filters">
        <div className="table-toolbar-actions">
          {personal ? (
            // «Meine Aufgaben» zeigt denselben Schalter wie Aufgaben › Pendenzen; «Alle» wechselt dorthin.
            <FilterTabs options={scopeOptions} value="my" onChange={(value) => value === "all" && router.push("/todos")} />
          ) : (
            allTodos !== null && <FilterTabs options={scopeOptions} value={scope} onChange={setScope} />
          )}
          <FilterTabs
            options={[
              { value: "open", label: t("statusOpenLabel"), count: counts.open },
              { value: "done", label: t("statusDoneLabel"), count: counts.done },
              { value: "all", label: t("allOption") },
            ]}
            value={statusFilter}
            onChange={setStatusFilter}
          />
          {allTags.length > 0 ? (
            <div className="todo-v2-tag-filter">
              <span className="todo-v2-tag-filter-label">{t("v2.tagFilterLabel")}</span>
              <SearchableSelect
                className="todo-v2-tag-select"
                options={allTags}
                getId={(tag) => tag}
                getLabel={(tag) => tag}
                value={tagFilter}
                onChange={(tag) => setTagFilter(tag)}
                nullLabel={t("allOption")}
              />
            </div>
          ) : null}
        </div>
        <div className="list-filter-search">
          <SearchInput value={search} onChange={setSearch} placeholder={t("searchPlaceholder")} />
        </div>
      </div>
      )}

      {/* Ohne «Sitzungen ansehen»: eigene Pendenzen ohne Protokoll, Protokoll-Pendenzen brauchen
          das Recht (Nutzerentscheid 1.12.2) */}
      {!can(session, "meetings.read") ? (
        <div data-testid="todos-protocol-permission-hint"><StatusBanner tone="info" message={t("noPermissionDescription")} /></div>
      ) : null}
      {showEmptyState ? (
        <EmptyState
          title={t("emptyTitle")}
          description={t("emptyDescription")}
          actions={
            <>
              {canEdit ? (
                <button type="button" className="button-primary" onClick={() => setShowCreate(true)}>
                  {t("addTodoButton")}
                </button>
              ) : null}
              <button type="button" className="button-secondary" onClick={() => setStatusFilter("done")}>
                {t("showDoneButton")}
              </button>
            </>
          }
          // Ohne «Entwürfe ansehen» erscheinen Pendenzen aus Protokollen erst nach dem Abschluss
          hint={can(session, "meetings.read_drafts") ? t("emptyHint") : t("emptyHintAfterClose")}
        />
      ) : view === "board" && !personal ? (
        BoardView ? <BoardView
          todos={boardFiltered}
          today={today}
          tagConfig={tagConfig}
          nameById={nameById}
          canEdit={canEdit}
          canToggle={canToggle}
          busy={busy}
          onToggle={(todo) => void cycleStatus(todo)}
          onOpen={(todo) => setEditTodoId(todo.id)}
          canOpen={canOpen}
          onReassign={reassign}
        /> : <TodoListSkeleton label={tCommon("loading")} rows={4} />
      ) : view === "calendar" ? (
        CalendarView ? (
          <CalendarView
            todos={searched}
            today={today}
            nameById={nameById}
            onOpenTodo={(todo) => setEditTodoId(todo.id)}
            canOpenTodo={canOpen}
          />
        ) : (
          <TodoListSkeleton label={tCommon("loading")} rows={4} />
        )
      ) : (
      <DataTable
        className={`data-table-todos todo-v2-table${personal ? " todo-v2-table-personal" : ""}`}
        columns={
          personal
            ? ["", { key: "task", label: t("colTask") }, { key: "due", label: t("v2.colDueSorted") }]
            : ["", { key: "task", label: t("colTask") }, { key: "assigned", label: t("colAssigned") }, { key: "due", label: t("v2.colDueSorted") }]
        }
        emptyMessage={t("noTodosFound")}
      >
        {groups.map((group) => (
          <Fragment key={group.key}>
            <tr className={`todo-v2-group todo-v2-group-${group.key}`}>
              <td colSpan={personal ? 3 : 4}>
                <span className="todo-v2-group-label">{groupLabels[group.key]}</span>
                <span className="todo-v2-group-count">{group.items.length}</span>
                {groupHint(group.key, group.items) ? <span className="todo-v2-group-hint">{groupHint(group.key, group.items)}</span> : null}
              </td>
            </tr>
            {group.entries.map((entry) => entry.kind === "todo" ? renderTodo(entry.todo) : (
              <Fragment key={`bundle:${entry.bundle.key}`}>
                <TodoEventBundleRow
                  bundle={entry.bundle}
                  today={today}
                  personal={personal}
                  expanded={!collapsedEvents.has(entry.bundle.key)}
                  onToggle={() => toggleEventCollapsed(entry.bundle.key)}
                />
                {!collapsedEvents.has(entry.bundle.key) ? entry.bundle.todos.map((todo, index, all) => renderTodo(todo, true, index === all.length - 1)) : null}
              </Fragment>
            ))}
          </Fragment>
        ))}
      </DataTable>
      )}

      {hasMore && (
        <div className="load-more-row" ref={loadMoreSentinelRef}>
          {isLoadingMore ? (
            <span className="muted">{t("loadingMore")}</span>
          ) : (
            <button type="button" className="button-secondary button-ghost" onClick={() => void loadMore()}>
              {t("loadMoreButton", { count: activeTodos.length })}
            </button>
          )}
        </div>
      )}

      {showCreate && <TodoCreateModal
        participants={participants}
        participantsHidden={!can(session, "participants.read")}
        canUploadFiles={can(session, "files.manage")}
        canUploadImages={can(session, "photos.manage")}
        canCollectSubmission={can(session, "submissions.manage")}
        canSetFine={finesEnabled && can(session, "fines.manage")}
        todoBlocks={todoBlocks}
        tagSuggestions={allTagSuggestions}
        onClose={() => setShowCreate(false)}
        onCreated={(created) => {
          setTodos((prev) => ({ all: [created, ...prev.all], my: prev.my }));
          setShowCreate(false);
        }}
      />}

      {editingTodo && isCollectiveParent(editingTodo) ? <TodoCollectiveModal
        key={editingTodo.id}
        todo={editingTodo}
        onOpenMember={setEditTodoId}
        canEdit={canEdit}
        showFine={finesEnabled && canEdit}
        canCollectSubmission={canEdit && can(session, "submissions.manage")}
        canReadSubmission={can(session, "submissions.read")}
        participants={participants}
        participantsHidden={!can(session, "participants.read")}
        tagSuggestions={allTagSuggestions}
        onClose={() => setEditTodoId(null)}
        onUpdated={(updated, removedChildId) => {
          const statusByChild = new Map((updated.collective_members ?? []).map((member) => [member.todo_id, member.todo_status_code]));
          const sync = (list: TodoListItem[]) => list
            .filter((item) => item.id !== removedChildId)
            .map((item) => item.id === updated.id
              ? { ...item, ...updated }
              : statusByChild.has(item.id)
                ? { ...item, todo_status_code: statusByChild.get(item.id) ?? item.todo_status_code, collective_total: updated.collective_total, collective_done: updated.collective_done }
                : item);
          setTodos((prev) => ({ all: sync(prev.all), my: sync(prev.my) }));
        }}
        onSaved={(updated) => {
          setTodos((prev) => ({
            all: prev.all.map((t) => t.id === updated.id ? { ...t, ...updated } : t),
            my: prev.my.map((t) => t.id === updated.id ? { ...t, ...updated } : t),
          }));
          setEditTodoId(null);
        }}
        onDeleted={() => {
          setTodos((prev) => ({
            all: prev.all.filter((t) => t.id !== editingTodo.id && t.parent_id !== editingTodo.id),
            my: prev.my.filter((t) => t.id !== editingTodo.id && t.parent_id !== editingTodo.id),
          }));
          setEditTodoId(null);
        }}
      /> : null}
      {editingTodo && !isCollectiveParent(editingTodo) && <TodoEditModal
        key={editingTodo.id}
        todo={editingTodo}
        canEdit={canEdit}
        ownOnly={!canEdit && canOpen(editingTodo)}
        participants={participants}
        participantsHidden={!can(session, "participants.read")}
        tagSuggestions={allTagSuggestions}
        showFine={finesEnabled && canEdit}
        canCollectSubmission={canEdit && can(session, "submissions.manage")}
        canReadSubmission={can(session, "submissions.read")}
        canUploadFiles={can(session, "files.manage")}
        canUploadImages={can(session, "photos.manage")}
        onUpdated={(updated) => {
          setTodos((prev) => ({
            all: prev.all.map((t) => t.id === updated.id ? { ...t, ...updated } : t),
            my: prev.my.map((t) => t.id === updated.id ? { ...t, ...updated } : t),
          }));
        }}
        onClose={() => setEditTodoId(null)}
        onSaved={(updated) => {
          setTodos((prev) => ({
            all: prev.all.map((t) => t.id === updated.id ? { ...t, ...updated } : t),
            my: prev.my.map((t) => t.id === updated.id ? { ...t, ...updated } : t),
          }));
          setEditTodoId(null);
        }}
        onDeleted={() => {
          setTodos((prev) => ({ all: prev.all.filter((t) => t.id !== editingTodo.id), my: prev.my.filter((t) => t.id !== editingTodo.id) }));
          setEditTodoId(null);
        }}
      />}

    </div>
  );
}
