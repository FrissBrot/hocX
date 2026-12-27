// Aufrufe der Zeiterfassung (backend/app/api/routes/time_tracking.py). Rechte prüft das Backend bei jedem Aufruf;
// hier steht nur, was die Oberfläche lädt.

import { ApiError, browserApiFetch } from "@/lib/api/client";
import type {
  TimeActivity,
  TimeBatchResult,
  TimeEntry,
  TimeEntryInput,
  TimeEntryList,
  TimeLock,
  TimeProjectOption,
  TimeSettings,
  TimeStatus,
} from "@/lib/time/types";

export type EntryQuery = {
  dateFrom?: string;
  dateTo?: string;
  projectId?: string | null;
  personId?: string | null;
  status?: TimeStatus[];
  mine?: boolean;
};

export function entryQueryString(query: EntryQuery, extra: Record<string, string> = {}): string {
  const params = new URLSearchParams();
  if (query.dateFrom) params.set("date_from", query.dateFrom);
  if (query.dateTo) params.set("date_to", query.dateTo);
  if (query.projectId) params.set("project_id", query.projectId);
  if (query.personId) params.set("person_id", query.personId);
  for (const status of query.status ?? []) params.append("status", status);
  if (query.mine) params.set("mine", "true");
  for (const [key, value] of Object.entries(extra)) params.set(key, value);
  const text = params.toString();
  return text ? `?${text}` : "";
}

/** Alle Einträge zu einem Filter, seitenweise (höchstens `max`, Standard 2000). */
export async function fetchEntries(query: EntryQuery, max = 2000): Promise<TimeEntryList> {
  const pageSize = 500;
  const items: TimeEntry[] = [];
  let total = 0;
  for (let offset = 0; offset < max; offset += pageSize) {
    const page = await browserApiFetch<TimeEntryList>(`/api/time/entries${entryQueryString(query, { limit: String(pageSize), offset: String(offset) })}`);
    items.push(...page.items);
    total = page.total;
    if (items.length >= total || page.items.length < pageSize) break;
  }
  return { items, total };
}

export function createEntry(input: TimeEntryInput): Promise<TimeEntry> {
  return browserApiFetch<TimeEntry>("/api/time/entries", { method: "POST", body: JSON.stringify(input) });
}

export function updateEntry(entry: Pick<TimeEntry, "id" | "lock_version">, input: TimeEntryInput): Promise<TimeEntry> {
  return browserApiFetch<TimeEntry>(`/api/time/entries/${entry.id}`, { method: "PUT", body: JSON.stringify({ ...input, lock_version: entry.lock_version }) });
}

export function deleteEntry(id: string): Promise<null> {
  return browserApiFetch<null>(`/api/time/entries/${id}`, { method: "DELETE" });
}

export function batch(action: "submit" | "withdraw" | "approve" | "reject", ids: string[], reason?: string): Promise<TimeBatchResult> {
  return browserApiFetch<TimeBatchResult>(`/api/time/entries/${action}`, {
    method: "POST",
    body: JSON.stringify(action === "reject" ? { entry_ids: ids, reason } : { entry_ids: ids }),
  });
}

export function fetchActivities(includeArchived = false): Promise<TimeActivity[]> {
  return browserApiFetch<TimeActivity[]>(`/api/time/activities${includeArchived ? "?include_archived=true" : ""}`);
}

export function fetchSettings(): Promise<TimeSettings> {
  return browserApiFetch<TimeSettings>("/api/time/settings");
}

export function fetchLocks(): Promise<TimeLock[]> {
  return browserApiFetch<TimeLock[]>("/api/time/locks");
}

type ProjectListItem = {
  id: string; number: number; title: string; status: string; archived: boolean;
  type: { id: string } | null; leader: { id: string } | null;
};
type ProjectType = { id: string; time_enabled: boolean; approval_required: boolean };

const OPEN_STATUSES = new Set(["planned", "active"]);

/** Sichtbare Projekte mit Zeiterfassung (Projektart «Zeit an»); `open` = darauf darf neu erfasst werden. */
export async function fetchTimeProjects(): Promise<TimeProjectOption[]> {
  const [types, first] = await Promise.all([
    browserApiFetch<ProjectType[]>("/api/project-types?include_archived=true"),
    browserApiFetch<{ items: ProjectListItem[]; total: number }>("/api/projects?archived=active&limit=200"),
  ]);
  const items = [...first.items];
  for (let offset = 200; offset < Math.min(first.total, 1000); offset += 200) {
    const page = await browserApiFetch<{ items: ProjectListItem[]; total: number }>(`/api/projects?archived=active&limit=200&offset=${offset}`);
    items.push(...page.items);
  }
  const byId = new Map(types.map((type) => [type.id, type]));
  return items
    .filter((project) => project.type && byId.get(project.type.id)?.time_enabled)
    .map((project) => ({
      id: project.id,
      number: project.number,
      title: project.title,
      status: project.status,
      approvalRequired: byId.get(project.type!.id)?.approval_required ?? true,
      open: OPEN_STATUSES.has(project.status) && !project.archived,
      leaderId: project.leader?.id ?? null,
    }))
    .sort((a, b) => b.number - a.number);
}

/** Fehlercode der Zeiterfassung («time_period_locked» → «period_locked»), sonst null. */
export function timeErrorCode(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  const detail = error.detail as { code?: unknown } | undefined;
  const code = typeof detail?.code === "string" ? detail.code : null;
  return code?.startsWith("time_") ? code.slice(5) : code;
}

export function timeErrorParams(error: unknown): Record<string, string | number> {
  if (!(error instanceof ApiError)) return {};
  const params = (error.detail as { params?: Record<string, unknown> } | undefined)?.params ?? {};
  return Object.fromEntries(Object.entries(params).filter(([, value]) => typeof value === "string" || typeof value === "number")) as Record<string, string | number>;
}
