"use client";

import "@/app/styles/approvals.css";
import "@/app/styles/editor-popups.css";

import type { Route } from "next";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ExpenseDialog } from "@/components/approvals/expense-dialog";
import { ExpenseLinks } from "@/components/approvals/expense-links";
import { ApprovalSubjectView } from "@/components/approvals/subject-views";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { LoadState } from "@/components/ui/load-state";
import { useReasonDialog } from "@/components/ui/reason-dialog";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { SidePanel } from "@/components/ui/side-panel";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ApiError } from "@/lib/api/client";
import { decideApproval, fetchApproval, fetchMine, fetchToDecide, requestChanges, withdrawApproval } from "@/lib/approvals/api";
import { deleteExpense, fetchExpense, fetchMyExpenses } from "@/lib/expenses/api";
import type { Expense, ExpenseSummary } from "@/lib/expenses/types";
import { WAITING_WARN_DAYS, type Approval, type ApprovalStatus, type ApprovalTask } from "@/lib/approvals/types";
import { formatDate, formatDateTime, formatRappen } from "@/lib/utils/format";

type View = "decide" | "mine" | "links";

const STATUS_VARIANT: Record<ApprovalStatus, "success" | "warning" | "danger" | "info" | "neutral"> = {
  open: "info",
  changes_requested: "warning",
  approved: "success",
  rejected: "danger",
  withdrawn: "neutral",
};

function errorCode(error: unknown): string | null {
  if (error instanceof ApiError && error.detail && typeof error.detail === "object" && "code" in error.detail) {
    return String((error.detail as { code: unknown }).code);
  }
  return null;
}

/**
 * «Zu entscheiden» und «Meine Anfragen» (1.20 K12, Brief F1/F2) oben in «Meine Aufgaben». Bestehende Freigaben
 * (Lieferantenrechnung mit Vier-Augen, eingereichte Zeit) erscheinen nur als Zeile mit Link in ihr Modul (Entscheid
 * E5 a); Anfragen öffnen den Seitenbereich mit Gegenstand, Verlauf und Entscheid. Eigene Anfragen sind nie
 * «zu entscheiden» (Vier-Augen, Backend). Der zweite Faktor bei Geld kommt vom Server (403 step_up_required).
 */
export function ApprovalsSection({ canDecide, canSubmitExpenses = false, canChooseProject = false, canManageLinks = false }: {
  canDecide: boolean;
  /** Persönliche Auslagen-Links ausstellen (1.20 K13 FU5, «Auslagen freigeben») */
  canManageLinks?: boolean;
  /** «Auslagen einreichen» (1.20 K13) und Abo-Funktion Finanzen */
  canSubmitExpenses?: boolean;
  canChooseProject?: boolean;
}) {
  const t = useTranslations("approvals");
  const locale = useLocale();
  const router = useRouter();
  const params = useSearchParams();
  const requested = params.get("view");
  const [view, setView] = useState<View>(
    requested === "links" && canManageLinks ? "links" : requested === "mine" || !canDecide ? "mine" : "decide",
  );
  const [tasks, setTasks] = useState<ApprovalTask[] | null>(null);
  const [mine, setMine] = useState<Approval[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [openId, setOpenId] = useState<string | null>(params.get("request"));
  const [drafts, setDrafts] = useState<ExpenseSummary[]>([]);
  const [editing, setEditing] = useState<Expense | "new" | null>(null);
  const confirm = useConfirm();

  const load = useCallback(async () => {
    setFailed(false);
    try {
      const [decideResult, mineResult] = await Promise.all([canDecide ? fetchToDecide() : Promise.resolve({ items: [], total: 0 }), fetchMine()]);
      setTasks(decideResult.items);
      setMine(mineResult.items);
      if (canSubmitExpenses) {
        const own = await fetchMyExpenses();
        setDrafts(own.items.filter((item) => item.status === "draft"));
      }
    } catch {
      setFailed(true);
    }
  }, [canDecide, canSubmitExpenses]);

  useEffect(() => {
    void load();
  }, [load]);

  function open(id: string | null) {
    setOpenId(id);
    const next = new URLSearchParams(params.toString());
    if (id) next.set("request", id);
    else next.delete("request");
    router.replace(`?${next.toString()}`, { scroll: false });
  }

  const openCount = mine?.filter((item) => item.status === "open" || item.status === "changes_requested").length ?? 0;
  if (!canDecide && !canSubmitExpenses && mine !== null && mine.length === 0 && !openId) return null;

  async function openDraft(id: string) {
    try {
      setEditing(await fetchExpense(id));
    } catch {
      setFailed(true);
    }
  }

  async function dropDraft(id: string) {
    if (!(await confirm({ message: t("deleteDraftConfirm"), tone: "danger", confirmLabel: t("deleteDraft") }))) return;
    try {
      await deleteExpense(id);
      await load();
    } catch {
      setFailed(true);
    }
  }

  return (
    <section className="panel approvals-section" aria-labelledby="approvals-title" data-help-id="approvals.section">
      <div className="page-header">
        <div>
          <h2 id="approvals-title" className="section-title">{t("title")}</h2>
          <p className="muted">{t("intro")}</p>
        </div>
        {canSubmitExpenses && (
          <button type="button" className="button-primary" data-help-id="expenses.new" onClick={() => setEditing("new")}>{t("newExpense")}</button>
        )}
        {canDecide && (
          <SegmentedControl<View>
            aria-label={t("viewLabel")}
            value={view}
            onChange={setView}
            options={[
              { value: "decide", label: t("viewDecide", { count: tasks?.length ?? 0 }) },
              { value: "mine", label: t("viewMine", { count: openCount }) },
              ...(canManageLinks ? [{ value: "links" as View, label: t("viewLinks") }] : []),
            ]}
          />
        )}
      </div>
      {tasks === null || mine === null ? (
        <LoadState failed={failed} onRetry={load} />
      ) : view === "links" ? (
        <ExpenseLinks />
      ) : view === "decide" ? (
        <DecideTable tasks={tasks} locale={locale} onOpen={open} />
      ) : (
        <>
          {drafts.length > 0 && (
            <ul className="approvals-mine-list" aria-label={t("draftsLabel")}>
              {drafts.map((draft) => (
                <li key={draft.id} className="approvals-draft">
                  <button type="button" className="approvals-mine-card" onClick={() => openDraft(draft.id)}>
                    <span className="approvals-mine-head"><Badge variant="neutral">{t("draft")}</Badge><span>{t("kind.expense_claim")}</span></span>
                    <strong>{draft.title}</strong>
                    <span className="muted">{formatRappen(draft.total_rappen, locale)}</span>
                  </button>
                  <button type="button" className="button-danger" onClick={() => dropDraft(draft.id)}>{t("deleteDraft")}</button>
                </li>
              ))}
            </ul>
          )}
          <MineList items={mine} locale={locale} onOpen={open} />
        </>
      )}
      {editing && (
        <ExpenseDialog expense={editing === "new" ? null : editing} canChooseProject={canChooseProject} onClose={() => setEditing(null)}
          onSaved={load} />
      )}
      {openId && <ApprovalPanel id={openId} onClose={() => open(null)} onChanged={load} />}
    </section>
  );
}

function DecideTable({ tasks, locale, onOpen }: { tasks: ApprovalTask[]; locale: string; onOpen: (id: string) => void }) {
  const t = useTranslations("approvals");
  return (
    <DataTable
      columns={[
        { key: "kind", label: t("col.kind") },
        { key: "title", label: t("col.title") },
        { key: "from", label: t("col.from") },
        { key: "amount", label: t("col.amount"), numeric: true },
        { key: "since", label: t("col.since") },
        { key: "action", label: t("col.action") },
      ]}
      emptyMessage={t("emptyDecide")}
    >
      {tasks.map((task) => (
        <tr key={`${task.source}:${task.id}`}>
          <td><Badge variant="neutral">{t(`kind.${task.kind}`)}</Badge></td>
          <td>{task.source === "time" ? t("timeTitle", { count: task.count, project: task.title }) : task.title}</td>
          <td>{task.requester_name ?? "–"}</td>
          <td className="num num-end">{task.amount_rappen !== null ? formatRappen(task.amount_rappen, locale) : task.minutes !== null ? t("hours", { hours: (task.minutes / 60).toFixed(2) }) : "–"}</td>
          <td className="num">
            {task.waiting_days >= WAITING_WARN_DAYS ? (
              <Badge variant="warning">{t("waitingDays", { count: task.waiting_days })}</Badge>
            ) : task.submitted_at ? formatDate(task.submitted_at) : "–"}
          </td>
          <td>
            {task.source === "approval" ? (
              <button type="button" className="button-secondary" onClick={() => onOpen(task.id)}>{t("review")}</button>
            ) : task.href ? (
              <Link className="button-secondary" href={task.href as Route}>{t("openModule")}</Link>
            ) : null}
          </td>
        </tr>
      ))}
    </DataTable>
  );
}

function MineList({ items, locale, onOpen }: { items: Approval[]; locale: string; onOpen: (id: string) => void }) {
  const t = useTranslations("approvals");
  if (items.length === 0) return <p className="muted">{t("emptyMine")}</p>;
  return (
    <ul className="approvals-mine-list">
      {items.map((item) => (
        <li key={item.id}>
          <button type="button" className="approvals-mine-card" onClick={() => onOpen(item.id)}>
            <span className="approvals-mine-head">
              <Badge variant={STATUS_VARIANT[item.status]}>{t(`status.${item.status}`)}</Badge>
              <span>{t(`kind.${item.kind}`)}</span>
            </span>
            <strong>{item.title}</strong>
            <span className="muted">
              {item.amount_rappen !== null ? formatRappen(item.amount_rappen, locale) : ""}
              {" · "}
              {t("submittedOn", { date: formatDate(item.submitted_at) })}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

function ApprovalPanel({ id, onClose, onChanged }: { id: string; onClose: () => void; onChanged: () => void }) {
  const t = useTranslations("approvals");
  const locale = useLocale();
  const showToast = useToast();
  const { requestReason, dialog } = useReasonDialog();
  const [item, setItem] = useState<Approval | null>(null);
  const [failed, setFailed] = useState(false);
  const [stale, setStale] = useState(false);
  const [busy, setBusy] = useState(false);
  const [subjectVersion, setSubjectVersion] = useState<number | null>(null);

  const load = useCallback(async () => {
    setFailed(false);
    try {
      setItem(await fetchApproval(id));
    } catch {
      setFailed(true);
    }
  }, [id]);

  useEffect(() => {
    void load();
  }, [load]);

  async function run(action: () => Promise<Approval>, done: string) {
    setBusy(true);
    try {
      setItem(await action());
      setStale(false);
      showToast(done, "success");
      onChanged();
    } catch (error) {
      const code = errorCode(error);
      if (code === "stale") {
        setStale(true);
        await load();
      } else {
        const key = code?.startsWith("invoice_") || code?.startsWith("partner_") ? "invoice" : code;
        showToast(t.has(`errors.${key}`) ? t(`errors.${key}`) : error instanceof Error ? error.message : t("errors.generic"), "error");
      }
    } finally {
      setBusy(false);
    }
  }

  async function approve() {
    if (!item) return;
    await run(() => decideApproval(item.id, { approve: true, revision: item.revision, subject_version: subjectVersion }, t("stepUp")), t("doneApproved"));
  }

  async function reject() {
    if (!item) return;
    const reason = await requestReason({ title: t("rejectTitle"), description: t("rejectText"), confirmLabel: t("reject"), tone: "danger", help: t("reasonHelp") });
    if (!reason) return;
    await run(() => decideApproval(item.id, { approve: false, revision: item.revision, reason }), t("doneRejected"));
  }

  async function askBack() {
    if (!item) return;
    const reason = await requestReason({ title: t("changesTitle"), description: t("changesText"), confirmLabel: t("askBack"), help: t("reasonHelp") });
    if (!reason) return;
    await run(() => requestChanges(item.id, { revision: item.revision, reason }), t("doneChanges"));
  }

  async function withdraw() {
    if (!item) return;
    await run(() => withdrawApproval(item.id), t("doneWithdrawn"));
  }

  const footer = item && (item.can_decide || item.can_withdraw) ? (
    <div className="modal-actions">
      {item.can_decide ? (
        <>
          <button type="button" className="button-ghost" disabled={busy} onClick={askBack}>{t("askBack")}</button>
          <button type="button" className="button-secondary" disabled={busy} onClick={reject}>{t("reject")}</button>
          <button type="button" className="button-primary" disabled={busy} onClick={approve}>{t("approve")}</button>
        </>
      ) : (
        <button type="button" className="button-secondary" disabled={busy} onClick={withdraw}>{t("withdraw")}</button>
      )}
    </div>
  ) : null;

  return (
    <SidePanel title={item ? item.title : t("title")} onClose={onClose} footer={footer} className="approvals-panel">
      {dialog}
      {item === null ? (
        <LoadState failed={failed} onRetry={load} />
      ) : (
        <div className="grid">
          <div>
            <Badge variant={STATUS_VARIANT[item.status]}>{t(`status.${item.status}`)}</Badge>{" "}
            <span className="muted">{t(`kind.${item.kind}`)}{item.revision > 1 ? ` · ${t("revision", { revision: item.revision })}` : ""}</span>
          </div>
          {stale && <StatusBanner tone="warning" message={t("staleBanner")} />}
          {item.is_mine && item.status === "open" && <StatusBanner tone="info" message={t("ownRequest")} />}
          {item.status === "changes_requested" && item.reason && <StatusBanner tone="warning" message={t("changesReason", { reason: item.reason })} />}
          {item.status === "rejected" && item.reason && <StatusBanner tone="error" message={t("rejectedReason", { reason: item.reason })} />}
          <dl className="approvals-facts">
            <dt>{t("col.from")}</dt>
            <dd>{item.requester_name ?? "–"}</dd>
            <dt>{t("col.amount")}</dt>
            <dd>{item.amount_rappen !== null ? formatRappen(item.amount_rappen, locale) : "–"}</dd>
            <dt>{t("submitted")}</dt>
            <dd>{formatDateTime(item.submitted_at, locale)}</dd>
            {item.decided_by_name && (
              <>
                <dt>{t("decidedBy")}</dt>
                <dd>{item.decided_by_name}{item.decided_at ? ` · ${formatDateTime(item.decided_at, locale)}` : ""}</dd>
              </>
            )}
          </dl>
          <ApprovalSubjectView approval={item} onSubjectVersion={setSubjectVersion} />
          <section aria-labelledby="approval-history">
            <h3 id="approval-history" className="section-title">{t("history")}</h3>
            <ol className="approvals-history">
              {item.history.map((entry, index) => (
                <li key={`${entry.created_at}-${index}`}>
                  <strong>{t(`action.${entry.action}`)}</strong>
                  <span className="muted"> · {entry.actor_name ?? t("system")} · {formatDateTime(entry.created_at, locale)}</span>
                  {entry.reason && <p>{entry.reason}</p>}
                </li>
              ))}
            </ol>
          </section>
        </div>
      )}
    </SidePanel>
  );
}
