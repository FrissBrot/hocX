"use client";

import "@/app/styles/time-settings.css";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { useTimeError } from "@/components/time/use-time-base";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { fetchActivities, fetchLocks, fetchSettings, fetchTimeProjects, timeErrorCode, timeErrorParams } from "@/lib/time/api";
import { addDays, localToday } from "@/lib/time/duration";
import type { TimeActivity, TimeLock, TimeProjectOption, TimeRate, TimeSettings } from "@/lib/time/types";
import type { FinanceBook, LedgerAccountChart } from "@/types/api";
import { formatDate, formatDateTime, formatMoney, formatMonthYear } from "@/lib/utils/format";

type Partner = { id: string; number: number; display_name: string };
/** Ertragskonto zur Auswahl (je Buch; mit mehreren Büchern steht das Buch vor dem Konto). */
type AccountOption = { id: string; label: string };

function accountText(account: { number: string | null; name: string | null }): string {
  const name = account.name ?? "";
  if (account.number && name) return `${account.number} ${name}`;
  return name || account.number || "";
}

/** Ertragskonten aller aktiven Bücher (wie der Verrechnen-Dialog: ohne Gruppen, Archiv, Rundung und Mahngebühren). */
async function loadAccountOptions(): Promise<AccountOption[]> {
  const books = (await browserApiFetch<FinanceBook[]>("/api/finance/books")).filter((book) => !book.is_archived);
  const charts = await Promise.all(books.map((book) => browserApiFetch<LedgerAccountChart>(`/api/finance/ledger-accounts?book=${book.id}`)));
  return charts.flatMap((chart, index) => (chart?.accounts ?? [])
    .filter((a) => (a.kind === "income" || a.kind === "clearing") && !a.is_group && !a.is_archived && a.template_key !== "rounding_difference" && a.template_key !== "dunning_fees")
    .map((a) => ({ id: a.id, label: books.length > 1 ? `${books[index].name} · ${accountText(a)}` : accountText(a) })));
}

/** Betrag in Franken («120», «120.50», «1'200.00») → Rappen; leer = 0; ungültig = null. */
export function parseRateInput(text: string): number | null {
  const normalized = text.replace(/['’\s]/g, "").replace(",", ".");
  if (normalized === "") return 0;
  if (!/^\d+(\.\d{1,2})?$/.test(normalized)) return null;
  const [francs, cents = ""] = normalized.split(".");
  return Number(francs) * 100 + Number(cents.padEnd(2, "0"));
}

function rateText(rappen: number): string {
  return `${Math.floor(rappen / 100)}.${String(rappen % 100).padStart(2, "0")}`;
}

/** Die letzten zwölf Monate bis heute (neuster zuerst), dazu alle gesperrten, als Liste der Monatssperre. */
export function monthList(locks: TimeLock[], today: string): string[] {
  const months = new Set(locks.map((lock) => lock.month.slice(0, 10)));
  let cursor = `${today.slice(0, 7)}-01`;
  for (let i = 0; i < 12; i += 1) {
    months.add(cursor);
    cursor = `${addDays(cursor, -1).slice(0, 7)}-01`;
  }
  return [...months].sort((a, b) => b.localeCompare(a));
}

/**
 * Einstellungen › Zeit (Brief 76): Tätigkeiten mit Grundsatz, abweichende Sätze je Projekt oder Kunde (gültig ab),
 * Rundung (Viertelstunde / 6 Minuten, kaufmännisch je Eintrag) und Monatssperre. Nur «Zeiterfassung einrichten»
 * (mit zweitem Faktor). Keine Sätze je Person, keine internen Kostensätze (Entscheid 8).
 */
export function TimeSettingsView({ currency, seesPartners, editsAccounts = false }: {
  currency: string; seesPartners: boolean; editsAccounts?: boolean;
}) {
  const t = useTranslations("time");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const errorText = useTimeError();
  const [activities, setActivities] = useState<TimeActivity[]>([]);
  const [settings, setSettings] = useState<TimeSettings | null>(null);
  const [locks, setLocks] = useState<TimeLock[]>([]);
  const [projects, setProjects] = useState<TimeProjectOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [round, setRound] = useState(0);
  const [editing, setEditing] = useState<TimeActivity | "new" | null>(null);
  const [ratesFor, setRatesFor] = useState<TimeActivity | null>(null);
  const reload = useCallback(() => setRound((value) => value + 1), []);
  const money = (rappen: number) => formatMoney(rappen / 100, currency, locale, { currencyFirst: true });

  useEffect(() => {
    let alive = true;
    setLoading(true);
    Promise.all([fetchActivities(true), fetchSettings(), fetchLocks(), fetchTimeProjects().catch(() => [])])
      .then(([a, s, l, p]) => {
        if (!alive) return;
        setActivities(a);
        setSettings(s);
        setLocks(l);
        setProjects(p);
        setFailed(false);
      })
      .catch(() => alive && setFailed(true))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [round]);

  async function run(action: () => Promise<unknown>, done: string) {
    try {
      await action();
      showToast(done, "success");
      reload();
      return true;
    } catch (error) {
      showToast(errorText(error), "error");
      return false;
    }
  }

  async function changeRounding(unit: 15 | 6) {
    if (!settings || unit === settings.rounding_unit) return;
    // Rückfrage nennt die neue Stufe und rechnet das Beispiel gleich mit ihr (Mockup «Einstellungen Zeit»)
    const ok = await confirm({
      title: t("settings.roundingConfirmTo", { unit: t(unit === 6 ? "settings.sixMinutes" : "settings.quarter") }),
      message: `${t("settings.roundingConfirm")} ${t(unit === 6 ? "settings.example6" : "settings.example15")}`,
      confirmLabel: t("settings.roundingConfirmButton"),
    });
    if (!ok) return;
    await run(() => browserApiFetch("/api/time/settings", { method: "PUT", body: JSON.stringify({ rounding_unit: unit, lock_version: settings.lock_version }) }), t("settings.saved"));
  }

  /** «Text ist Pflicht» bzw. Wochen-Erinnerung (Abschnitt «Erfassung»): nur das geänderte Feld. */
  async function changeCapture(field: "text_required" | "week_reminder", value: boolean) {
    if (!settings || settings[field] === value) return;
    await run(() => browserApiFetch("/api/time/settings", { method: "PUT", body: JSON.stringify({ [field]: value, lock_version: settings.lock_version }) }), t("settings.saved"));
  }

  async function lockMonth(month: string) {
    try {
      await browserApiFetch("/api/time/locks", { method: "POST", body: JSON.stringify({ month, include_open: false }) });
      showToast(t("settings.locked", { month: formatMonthYear(month, locale) }), "success");
      reload();
    } catch (error) {
      if (timeErrorCode(error) !== "period_has_open_entries") {
        showToast(errorText(error), "error");
        return;
      }
      const open = Number(timeErrorParams(error).open ?? 0);
      const ok = await confirm({ title: t("settings.lockOpenTitle"), message: t("settings.lockOpen", { count: open }), confirmLabel: t("settings.lockAnyway") });
      if (!ok) return;
      await run(() => browserApiFetch("/api/time/locks", { method: "POST", body: JSON.stringify({ month, include_open: true }) }), t("settings.locked", { month: formatMonthYear(month, locale) }));
    }
  }

  async function unlockMonth(month: string) {
    const ok = await confirm({ title: t("settings.unlockTitle", { month: formatMonthYear(month, locale) }), message: t("settings.unlockText"), confirmLabel: t("settings.unlock") });
    if (!ok) return;
    await run(() => browserApiFetch(`/api/time/locks/${month}`, { method: "DELETE" }), t("settings.unlocked"));
  }

  // Ladeanzeige nur beim ersten Laden: nach dem Speichern bleiben Seite, Bildlauf und offene Dialoge stehen
  if ((loading && !settings) || failed) return <LoadState failed={failed} onRetry={reload} />;
  const unit = settings?.rounding_unit ?? 15;
  const lockMap = new Map(locks.map((lock) => [lock.month.slice(0, 10), lock]));
  const today = localToday();

  return (
    <div className="section-stack time-settings">
      <section className="section-card" aria-labelledby="time-activities">
        <div className="u-flex u-between u-wrap u-gap-3">
          <div>
            <h2 id="time-activities" className="section-title">{t("settings.activities")}</h2>
            <p className="muted">{t("settings.activitiesIntro")}</p>
          </div>
          <button type="button" className="button-primary" onClick={() => setEditing("new")} data-help-id="time.settings.new_activity">{t("settings.newActivity")}</button>
        </div>
        <DataTable
          columns={[
            { key: "name", label: t("settings.colName") },
            { key: "billable", label: t("settings.colBillable") },
            { key: "rate", label: t("settings.colRate", { currency }), numeric: true },
            { key: "account", label: t("settings.colIncomeAccount") },
            { key: "actions", label: t("settings.colActions") },
          ]}
          emptyMessage={t("settings.noActivities")}
        >
          {activities.map((activity) => (
            <tr key={activity.id}>
              <td>
                <button type="button" className="table-row-link" onClick={() => setEditing(activity)}>{activity.name}</button>
                {activity.archived_at ? <> <Badge>{t("settings.archived")}</Badge></> : null}
              </td>
              <td>{activity.billable_default ? t("settings.yes") : t("settings.no")}</td>
              <td className="num num-end">{activity.rate_rappen === null ? t("settings.rateHidden") : activity.rate_rappen ? money(activity.rate_rappen) : "–"}</td>
              <td>
                {activity.income_account ? accountText(activity.income_account)
                  : activity.has_income_account ? t("settings.accountSet")
                    : <span className="muted">{t("settings.accountDefault")}</span>}
              </td>
              <td>
                <ActionMenu
                  ariaLabel={t("settings.actionsFor", { name: activity.name })}
                  items={[
                    { label: t("settings.edit"), onClick: () => setEditing(activity) },
                    { label: t("settings.rates"), onClick: () => setRatesFor(activity) },
                    activity.archived_at
                      ? { label: t("settings.restore"), onClick: () => void run(() => browserApiFetch(`/api/time/activities/${activity.id}/restore`, { method: "POST" }), t("settings.saved")) }
                      : {
                        label: t("settings.archive"),
                        onClick: async () => {
                          if (!(await confirm({ title: t("settings.archiveTitle", { name: activity.name }), message: t("settings.archiveText"), confirmLabel: t("settings.archive") }))) return;
                          await run(() => browserApiFetch(`/api/time/activities/${activity.id}/archive`, { method: "POST" }), t("settings.saved"));
                        },
                      },
                    {
                      label: t("settings.delete"), danger: true,
                      onClick: async () => {
                        if (!(await confirm({ message: t("settings.deleteConfirm", { name: activity.name }), tone: "danger", confirmLabel: t("settings.delete") }))) return;
                        await run(() => browserApiFetch(`/api/time/activities/${activity.id}`, { method: "DELETE" }), t("settings.deleted"));
                      },
                    },
                  ]}
                />
              </td>
            </tr>
          ))}
        </DataTable>
      </section>

      <div className="time-settings-split">
      <section className="section-card" aria-labelledby="time-rounding">
        <h2 id="time-rounding" className="section-title">{t("settings.rounding")}</h2>
        <SegmentedControl
          options={[{ value: "15", label: t("settings.quarter") }, { value: "6", label: t("settings.sixMinutes") }]}
          value={String(unit) as "15" | "6"}
          onChange={(value) => void changeRounding(Number(value) as 15 | 6)}
          aria-label={t("settings.rounding")}
        />
        <p className="time-rounding-example" aria-live="polite">{t(unit === 6 ? "settings.example6" : "settings.example15")}</p>
        <p className="field-help">{t("settings.roundingRule")}</p>
      </section>

      <section className="section-card" aria-labelledby="time-capture" data-help-id="time.settings.capture">
        <h2 id="time-capture" className="section-title">{t("settings.capture")}</h2>
        <p className="muted">{t("settings.captureIntro")}</p>
        <Switch
          checked={settings?.text_required ?? false}
          onChange={(value) => void changeCapture("text_required", value)}
          label={t("settings.textRequired")}
          help={t("settings.textRequiredHelp")}
        />
        <Switch
          checked={settings?.week_reminder ?? true}
          onChange={(value) => void changeCapture("week_reminder", value)}
          label={t("settings.weekReminder")}
          help={t("settings.weekReminderHelp")}
        />
      </section>
      </div>

      <section className="section-card" aria-labelledby="time-locks">
        <h2 id="time-locks" className="section-title">{t("settings.locks")}</h2>
        <p className="muted">{t("settings.locksIntro")}</p>
        <DataTable columns={[{ key: "month", label: t("settings.colMonth") }, { key: "status", label: t("settings.colStatus") }, { key: "actions", label: t("settings.colActions") }]}>
          {monthList(locks, today).map((month) => {
            const lock = lockMap.get(month);
            return (
              <tr key={month}>
                <td>{formatMonthYear(month, locale)}</td>
                <td>
                  {lock ? (
                    <span className="u-flex u-gap-2 u-center u-wrap">
                      <Badge variant="neutral">{t("settings.lockedBadge")}</Badge>
                      <span className="muted">
                        {lock.locked_by
                          ? t("settings.lockedAtBy", { at: formatDateTime(lock.locked_at, locale), name: lock.locked_by })
                          : t("settings.lockedAt", { at: formatDateTime(lock.locked_at, locale) })}
                      </span>
                    </span>
                  ) : <Badge variant="success">{t("settings.open")}</Badge>}
                </td>
                <td>
                  {lock ? (
                    <button type="button" className="button-secondary" onClick={() => void unlockMonth(month)}>{t("settings.unlock")}</button>
                  ) : (
                    <button type="button" className="button-secondary" onClick={() => void lockMonth(month)} data-help-id="time.settings.lock_month">{t("settings.lock")}</button>
                  )}
                </td>
              </tr>
            );
          })}
        </DataTable>
      </section>

      {editing ? (
        <ActivityDialog
          activity={editing === "new" ? null : editing}
          currency={currency}
          editsAccounts={editsAccounts}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            reload();
          }}
        />
      ) : null}
      {ratesFor ? <RatesDialog activity={ratesFor} projects={projects} seesPartners={seesPartners} currency={currency} onClose={() => setRatesFor(null)} /> : null}
    </div>
  );
}

function ActivityDialog({ activity, currency, editsAccounts, onClose, onSaved }: {
  activity: TimeActivity | null; currency: string; editsAccounts: boolean; onClose: () => void; onSaved: () => void;
}) {
  const t = useTranslations("time");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const errorText = useTimeError();
  const [name, setName] = useState(activity?.name ?? "");
  const [billable, setBillable] = useState(activity?.billable_default ?? true);
  const [rate, setRate] = useState(activity?.rate_rappen ? rateText(activity.rate_rappen) : "");
  const [busy, setBusy] = useState(false);
  const [accounts, setAccounts] = useState<AccountOption[]>([]);
  const [accountId, setAccountId] = useState<string | null>(activity?.income_account?.id ?? null);
  const rappen = parseRateInput(rate);
  const valid = name.trim().length > 0 && rappen !== null;

  useEffect(() => {
    if (!editsAccounts) return;
    let alive = true;
    loadAccountOptions().then((rows) => alive && setAccounts(rows)).catch(() => alive && setAccounts([]));
    return () => {
      alive = false;
    };
  }, [editsAccounts]);

  async function save() {
    if (!valid) return;
    setBusy(true);
    try {
      const body = {
        name: name.trim(), billable_default: billable, rate_rappen: rappen,
        // Konto nur senden, wer es wählen darf (der Server verlangt dafür «Finanzen verwalten», Entscheid K3)
        ...(editsAccounts ? { income_account_id: accountId } : {}),
      };
      if (activity) await browserApiFetch(`/api/time/activities/${activity.id}`, { method: "PUT", body: JSON.stringify({ ...body, lock_version: activity.lock_version }) });
      else await browserApiFetch("/api/time/activities", { method: "POST", body: JSON.stringify(body) });
      showToast(t("settings.saved"), "success");
      onSaved();
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      size="m"
      title={activity ? t("settings.editActivity") : t("settings.newActivity")}
      onClose={onClose}
      footer={(
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{tCommon("cancel")}</button>
          <button type="button" className="button-primary" onClick={() => void save()} disabled={!valid || busy}>{tCommon("save")}</button>
        </div>
      )}
    >
      <div className="grid">
        <label className="field-stack">
          <span className="field-label">{t("settings.colName")}</span>
          <input value={name} onChange={(event) => setName(event.target.value)} maxLength={100} autoFocus />
        </label>
        <Switch checked={billable} onChange={setBillable} label={t("settings.billableDefault")} help={t("settings.billableHelp")} />
        <label className="field-stack">
          <span className="field-label">{t("settings.baseRate", { currency })}</span>
          <input inputMode="decimal" value={rate} onChange={(event) => setRate(event.target.value)} aria-invalid={rappen === null} />
          <span className="field-help">{activity?.rate_rappen === null ? t("settings.rateHiddenHelp") : t("settings.baseRateHelp")}</span>
        </label>
        {editsAccounts ? (
          <label className="field-stack">
            <span className="field-label">{t("settings.incomeAccount")}</span>
            <SearchableSelect
              options={accounts}
              getId={(o) => o.id}
              getLabel={(o) => o.label}
              value={accountId}
              onChange={(o) => setAccountId(o?.id ?? null)}
              nullLabel={t("settings.accountDefault")}
            />
            <span className="field-help">{t("settings.incomeAccountHelp")}</span>
          </label>
        ) : activity?.income_account ? (
          <p className="field-help">{t("settings.incomeAccountReadOnly", { account: accountText(activity.income_account) })}</p>
        ) : null}
      </div>
    </Modal>
  );
}

function RatesDialog({ activity, projects, seesPartners, currency, onClose }: {
  activity: TimeActivity; projects: TimeProjectOption[]; seesPartners: boolean; currency: string; onClose: () => void;
}) {
  const t = useTranslations("time");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const errorText = useTimeError();
  const [rates, setRates] = useState<TimeRate[] | null>(null);
  const [partners, setPartners] = useState<Partner[]>([]);
  const [scope, setScope] = useState<"base" | "project" | "partner">("project");
  const [targetId, setTargetId] = useState<string | null>(null);
  const [validFrom, setValidFrom] = useState(localToday());
  const [rate, setRate] = useState("");
  const [busy, setBusy] = useState(false);
  const [round, setRound] = useState(0);
  const money = (rappen: number) => formatMoney(rappen / 100, currency, locale, { currencyFirst: true });

  useEffect(() => {
    let alive = true;
    browserApiFetch<TimeRate[]>(`/api/time/activities/${activity.id}/rates`).then((rows) => alive && setRates(rows)).catch(() => alive && setRates([]));
    return () => {
      alive = false;
    };
  }, [activity.id, round]);
  useEffect(() => {
    if (!seesPartners) return;
    browserApiFetch<{ items: Partner[] }>("/api/partners?role=customer&limit=200").then((page) => setPartners(page.items)).catch(() => setPartners([]));
  }, [seesPartners]);

  const projectName = useMemo(() => new Map(projects.map((project) => [project.id, `${project.number} · ${project.title}`])), [projects]);
  const partnerName = useMemo(() => new Map(partners.map((partner) => [partner.id, `${partner.number} · ${partner.display_name}`])), [partners]);
  const rappen = parseRateInput(rate);
  const valid = rappen !== null && rate.trim() !== "" && Boolean(validFrom) && (scope === "base" || Boolean(targetId));

  async function add() {
    if (!valid) return;
    setBusy(true);
    try {
      await browserApiFetch(`/api/time/activities/${activity.id}/rates`, {
        method: "POST",
        body: JSON.stringify({ valid_from: validFrom, rate_rappen: rappen, ...(scope === "project" ? { project_id: targetId } : scope === "partner" ? { partner_id: targetId } : {}) }),
      });
      showToast(t("settings.rateAdded"), "success");
      setRate("");
      setRound((value) => value + 1);
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      setBusy(false);
    }
  }

  async function remove(row: TimeRate) {
    if (!(await confirm({ message: t("settings.rateDeleteConfirm"), tone: "danger", confirmLabel: t("settings.delete") }))) return;
    try {
      await browserApiFetch(`/api/time/activities/${activity.id}/rates/${row.id}`, { method: "DELETE" });
      setRound((value) => value + 1);
    } catch (error) {
      showToast(errorText(error), "error");
    }
  }

  const appliesTo = (row: TimeRate) =>
    row.scope === "project" ? projectName.get(row.project_id ?? "") ?? t("settings.scopeProject")
      : row.scope === "partner" ? partnerName.get(row.partner_id ?? "") ?? t("settings.scopePartner")
        : t("settings.scopeBase");

  return (
    <Modal open size="l" title={t("settings.ratesTitle", { name: activity.name })} description={t("settings.ratesIntro")} onClose={onClose}>
      <div className="grid">
        {rates === null ? <LoadState failed={false} onRetry={() => setRound((value) => value + 1)} /> : (
          <DataTable
            columns={[{ key: "scope", label: t("settings.colAppliesTo") }, { key: "from", label: t("settings.colValidFrom") }, { key: "rate", label: t("settings.colRate", { currency }), numeric: true }, { key: "actions", label: t("settings.colActions") }]}
            emptyMessage={t("settings.noRates")}
          >
            {rates.map((row) => (
              <tr key={row.id}>
                <td>{appliesTo(row)}</td>
                <td className="num">{formatDate(row.valid_from)}</td>
                <td className="num num-end">{money(row.rate_rappen)}</td>
                <td><button type="button" className="button-icon-soft button-icon-soft-danger" onClick={() => void remove(row)} aria-label={t("settings.delete")}>✕</button></td>
              </tr>
            ))}
          </DataTable>
        )}
        <h3 className="section-title">{t("settings.addRate")}</h3>
        <SegmentedControl
          options={[
            { value: "project", label: t("settings.scopeProject") },
            ...(seesPartners ? [{ value: "partner" as const, label: t("settings.scopePartner") }] : []),
            { value: "base", label: t("settings.scopeBase") },
          ]}
          value={scope}
          onChange={(value) => {
            setScope(value);
            setTargetId(null);
          }}
          aria-label={t("settings.colAppliesTo")}
        />
        <div className="time-rate-form">
          {scope === "project" ? (
            <label className="field-stack">
              <span className="field-label">{t("settings.scopeProject")}</span>
              <SearchableSelect options={projects} getId={(o) => o.id} getLabel={(o) => `${o.number} · ${o.title}`} value={targetId} onChange={(o) => setTargetId(o?.id ?? null)} />
            </label>
          ) : scope === "partner" ? (
            <label className="field-stack">
              <span className="field-label">{t("settings.scopePartner")}</span>
              <SearchableSelect options={partners} getId={(o) => o.id} getLabel={(o) => `${o.number} · ${o.display_name}`} value={targetId} onChange={(o) => setTargetId(o?.id ?? null)} />
            </label>
          ) : null}
          <label className="field-stack">
            <span className="field-label">{t("settings.colValidFrom")}</span>
            <DateInput value={validFrom} onChange={setValidFrom} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("settings.colRate", { currency })}</span>
            <input inputMode="decimal" value={rate} onChange={(event) => setRate(event.target.value)} aria-invalid={rappen === null} />
          </label>
        </div>
        <p className="field-help">{t("settings.rateFrozen")}</p>
        <div className="modal-actions">
          <button type="button" className="button-primary" onClick={() => void add()} disabled={!valid || busy}>{t("settings.addRate")}</button>
        </div>
        {rates !== null && activity.rate_rappen === null ? <StatusBanner tone="info" message={t("settings.rateHiddenHelp")} /> : null}
      </div>
    </Modal>
  );
}
