"use client";

import "@/app/styles/time.css";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { useTimeBase, useTimeError } from "@/components/time/use-time-base";
import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { ProtectedExportForm, ProtectedExportModal } from "@/components/ui/protected-export-modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select } from "@/components/ui/select";
import { StatTile } from "@/components/ui/stat-tile";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { entryQueryString, fetchEntries } from "@/lib/time/api";
import { addDays, formatHours, isoWeek, localToday, mondayOf } from "@/lib/time/duration";
import type { TimeEntry, TimeGroupBy, TimeProjectRef, TimeRef, TimeReport, TimeStatus } from "@/lib/time/types";
import { formatDate } from "@/lib/utils/format";

type Period = "week" | "month" | "year" | "custom";
type Grouping = TimeGroupBy | "week";
type Row = { key: string; label: string; minutes: number; billable: number; billed: number; open: number };

function rangeOf(period: Period, today: string): { from: string; to: string } {
  if (period === "week") return { from: mondayOf(today), to: addDays(mondayOf(today), 6) };
  if (period === "year") return { from: `${today.slice(0, 4)}-01-01`, to: `${today.slice(0, 4)}-12-31` };
  const from = `${today.slice(0, 7)}-01`;
  const next = new Date(Date.UTC(Number(today.slice(0, 4)), Number(today.slice(5, 7)), 1)).toISOString().slice(0, 10);
  return { from, to: addDays(next, -1) };
}

function keyOf(key: TimeRef | TimeProjectRef | null): string {
  return key?.id ?? (key && "name" in key ? `name:${key.name}` : "");
}

/** Wochen-Summen (gerundete Minuten) für das Diagramm; Wochen ohne Zeit erscheinen mit 0. */
export function weeklySums(entries: TimeEntry[], from: string, to: string): { monday: string; minutes: number }[] {
  const weeks = new Map<string, number>();
  for (let monday = mondayOf(from); monday <= to; monday = addDays(monday, 7)) weeks.set(monday, 0);
  for (const entry of entries) {
    if (entry.status === "rejected") continue;
    const monday = mondayOf(entry.work_date);
    weeks.set(monday, (weeks.get(monday) ?? 0) + entry.rounded_minutes);
  }
  return [...weeks.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([monday, minutes]) => ({ monday, minutes }));
}

/**
 * Zeit › Auswertung (Brief 77): Summen nach Projekt, Person, Tätigkeit oder Woche mit «verrechenbar», «verrechnet»
 * und «offen» (freigegeben, verrechenbar, noch nicht verrechnet), Balken je Woche mit Wertetabelle, CSV
 * (verschlüsselt) und Stundennachweis-PDF. Summen aus gerundeten Minuten wie Rechnung und Wochenblatt-Rundung.
 * Ohne «Zeit freigeben»/«Alle Zeiten ansehen» nur die eigene Zeit (Personenfilter fehlt). Keine Sätze, keine Beträge.
 */
export function TimeReportsView({ seesOthers, canExport }: { seesOthers: boolean; canExport: boolean }) {
  const t = useTranslations("time");
  const showToast = useToast();
  const errorText = useTimeError();
  const base = useTimeBase();
  const today = localToday();
  const [period, setPeriod] = useState<Period>("month");
  const [custom, setCustom] = useState(rangeOf("month", today));
  const span = period === "custom" ? custom : rangeOf(period, today);
  const [grouping, setGrouping] = useState<Grouping>("project");
  const [projectId, setProjectId] = useState<string | null>(null);
  const [personId, setPersonId] = useState<string | null>(null);
  const [status, setStatus] = useState<"all" | TimeStatus>("all");
  const [reports, setReports] = useState<{ all: TimeReport; billed: TimeReport; approved: TimeReport } | null>(null);
  const [entries, setEntries] = useState<TimeEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [round, setRound] = useState(0);
  const [csvOpen, setCsvOpen] = useState(false);
  const [pdfOpen, setPdfOpen] = useState(false);
  const reload = useCallback(() => setRound((value) => value + 1), []);

  const query = useMemo(() => ({
    dateFrom: span.from, dateTo: span.to, projectId, personId: seesOthers ? personId : null,
    status: status === "all" ? undefined : [status],
  }), [span.from, span.to, projectId, personId, status, seesOthers]);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    const groupBy = grouping === "week" ? "project" : grouping;
    const report = (statuses?: TimeStatus[]) =>
      browserApiFetch<TimeReport>(`/api/time/report${entryQueryString({ ...query, status: statuses ?? query.status }, { group_by: groupBy })}`);
    // «verrechnet»/«offen» passen sich dem Statusfilter an: bei einem anderen Status sind sie leer
    const only = (wanted: TimeStatus) => (status === "all" || status === wanted ? report([wanted]) : Promise.resolve(null));
    Promise.all([report(), only("billed"), only("approved"), fetchEntries(query, 5000)])
      .then(([all, billed, approved, list]) => {
        if (!alive) return;
        const empty: TimeReport = { ...all, groups: [], minutes: 0, billable_minutes: 0, entries: 0, amount_rappen: null };
        setReports({ all, billed: billed ?? empty, approved: approved ?? empty });
        setEntries(list.items);
        setFailed(false);
      })
      .catch((error) => {
        if (!alive) return;
        setFailed(true);
        showToast(errorText(error), "error");
      })
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [query, grouping, status, round, showToast, errorText]);

  // Ohne Recht auf fremde Zeit liefert das Backend ohnehin nur eigene Einträge; der Bericht hat kein «mine», er
  // zählt dieselben sichtbaren Einträge (eigene + selbst erfasste).
  const rows: Row[] = useMemo(() => {
    if (!reports) return [];
    if (grouping === "week") {
      const map = new Map<string, Row>();
      for (const entry of entries) {
        if (entry.status === "rejected" && status !== "rejected") continue;
        const monday = mondayOf(entry.work_date);
        const row = map.get(monday) ?? { key: monday, label: t("approvals.weekShort", { week: isoWeek(monday) }) + ` · ${formatDate(monday)}`, minutes: 0, billable: 0, billed: 0, open: 0 };
        row.minutes += entry.rounded_minutes;
        if (entry.billable) row.billable += entry.rounded_minutes;
        if (entry.status === "billed") row.billed += entry.rounded_minutes;
        if (entry.status === "approved" && entry.billable) row.open += entry.rounded_minutes;
        map.set(monday, row);
      }
      return [...map.values()].sort((a, b) => b.key.localeCompare(a.key));
    }
    const billed = new Map(reports.billed.groups.map((group) => [keyOf(group.key), group.minutes]));
    const approved = new Map(reports.approved.groups.map((group) => [keyOf(group.key), group.billable_minutes]));
    return reports.all.groups.map((group) => {
      const key = keyOf(group.key);
      const label = group.key === null ? t("reports.hidden") : "number" in group.key ? `${group.key.number} · ${group.key.title}` : group.key.name;
      return { key: key || label, label, minutes: group.minutes, billable: group.billable_minutes, billed: billed.get(key) ?? 0, open: approved.get(key) ?? 0 };
    });
  }, [reports, entries, grouping, status, t]);

  const totals = reports ? {
    minutes: reports.all.minutes,
    billable: reports.all.billable_minutes,
    billed: reports.billed.minutes,
    open: reports.approved.billable_minutes,
  } : null;
  const weeks = useMemo(() => weeklySums(entries, span.from, span.to), [entries, span.from, span.to]);
  const maxWeek = Math.max(1, ...weeks.map((week) => week.minutes));
  const people = useMemo(() => {
    const map = new Map<string, string>();
    for (const entry of entries) if (entry.person.id) map.set(entry.person.id, entry.person.name);
    return [...map.entries()].map(([id, name]) => ({ id, name })).sort((a, b) => a.name.localeCompare(b.name));
  }, [entries]);
  const percent = totals && totals.minutes > 0 ? Math.round((totals.billable / totals.minutes) * 100) : 0;
  function resetFilters() {
    setPeriod("month");
    setProjectId(null);
    setPersonId(null);
    setStatus("all");
  }
  const filterBody = { date_from: span.from, date_to: span.to, project_id: projectId, person_id: seesOthers ? personId : null, status: status === "all" ? [] : [status] };

  return (
    <div className="grid time-page">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("reports.title")}</h1>
          <p className="muted">{seesOthers ? t("reports.intro") : t("reports.introOwn")}</p>
        </div>
        <div className="u-flex u-gap-2 u-wrap">
          {canExport ? (
            <button type="button" className="button-secondary" onClick={() => setCsvOpen(true)} data-help-id="time.reports.csv">{t("reports.csv")}</button>
          ) : null}
          <button type="button" className="button-primary" onClick={() => setPdfOpen(true)} data-help-id="time.reports.timesheet">{t("reports.timesheet")}</button>
        </div>
      </div>

      <div className="time-filters">
        <div className="field-stack">
          <span className="field-label" id="time-report-period">{t("reports.period")}</span>
          <SegmentedControl
            options={(["week", "month", "year", "custom"] as const).map((value) => ({ value, label: t(`reports.periods.${value}`) }))}
            value={period}
            onChange={setPeriod}
            aria-labelledby="time-report-period"
          />
        </div>
        {period === "custom" ? (
          <div className="two-col time-custom-range">
            <label className="field-stack">
              <span className="field-label">{t("reports.from")}</span>
              <DateInput value={custom.from} onChange={(value) => value && setCustom((current) => ({ ...current, from: value }))} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("reports.to")}</span>
              <DateInput value={custom.to} onChange={(value) => value && setCustom((current) => ({ ...current, to: value }))} min={custom.from} />
            </label>
          </div>
        ) : null}
        <label className="field-stack time-filter-field">
          <span className="field-label">{t("approvals.project")}</span>
          <SearchableSelect
            options={base.projects}
            getId={(option) => option.id}
            getLabel={(option) => `${option.number} · ${option.title}`}
            value={projectId}
            onChange={(option) => setProjectId(option?.id ?? null)}
            nullLabel={t("approvals.allProjects")}
            placeholder={t("approvals.allProjects")}
          />
        </label>
        {seesOthers ? (
          <label className="field-stack time-filter-field">
            <span className="field-label">{t("approvals.person")}</span>
            <SearchableSelect
              options={people}
              getId={(option) => option.id}
              getLabel={(option) => option.name}
              value={personId}
              onChange={(option) => setPersonId(option?.id ?? null)}
              nullLabel={t("approvals.allPeople")}
              placeholder={t("approvals.allPeople")}
            />
          </label>
        ) : null}
        <label className="field-stack">
          <span className="field-label">{t("reports.status")}</span>
          <Select value={status} onChange={(event) => setStatus(event.target.value as "all" | TimeStatus)}>
            <option value="all">{t("reports.statusAll")}</option>
            {(["draft", "submitted", "approved", "billed", "rejected"] as const).map((value) => (
              <option key={value} value={value}>{t(`status.${value}`)}</option>
            ))}
          </Select>
        </label>
      </div>

      {loading || failed || !totals ? (
        <LoadState failed={failed} onRetry={reload} />
      ) : totals.minutes === 0 && rows.length === 0 ? (
        <div className="panel time-empty">
          <h2 className="section-title">{t("reports.emptyTitle")}</h2>
          <p className="muted">{t("reports.emptyText")}</p>
          <button type="button" className="button-secondary" onClick={resetFilters}>{t("reports.resetFilters")}</button>
        </div>
      ) : (
        <>
          <div className="time-tiles">
            <StatTile label={t("reports.tileTotal")} value={t("hours", { hours: formatHours(totals.minutes) })} />
            <StatTile label={t("reports.tileBillable")} value={`${percent} %`} hint={t("hours", { hours: formatHours(totals.billable) })}>
              <span className="time-meter" role="img" aria-label={`${percent} %`}><span style={{ width: `${Math.min(100, percent)}%` }} /></span>
            </StatTile>
            <StatTile label={t("reports.tileBilled")} value={t("hours", { hours: formatHours(totals.billed) })} />
            <StatTile label={t("reports.tileOpen")} value={t("hours", { hours: formatHours(totals.open) })} hint={t("reports.openHint")} />
          </div>

          <div className="field-stack">
            <span className="field-label" id="time-report-group">{t("reports.groupBy")}</span>
            <SegmentedControl
              options={(["project", "person", "activity", "week"] as const)
                .filter((value) => value !== "person" || seesOthers)
                .map((value) => ({ value, label: t(`reports.groups.${value}`) }))}
              value={grouping}
              onChange={setGrouping}
              aria-labelledby="time-report-group"
            />
          </div>

          <DataTable
            columns={[
              { key: "label", label: t(`reports.groups.${grouping}`) },
              { key: "hours", label: t("reports.colHours"), numeric: true },
              { key: "billable", label: t("reports.colBillable"), numeric: true },
              { key: "billed", label: t("reports.colBilled"), numeric: true },
              { key: "open", label: t("reports.colOpen"), numeric: true },
            ]}
            emptyMessage={t("reports.empty")}
          >
            {rows.map((row) => (
              <tr key={row.key}>
                <td>{row.label}</td>
                <td className="num num-end">{formatHours(row.minutes)}</td>
                <td className="num num-end">{formatHours(row.billable)}</td>
                <td className="num num-end">{formatHours(row.billed)}</td>
                <td className="num num-end">{formatHours(row.open)}</td>
              </tr>
            ))}
            {rows.length > 0 ? (
              <tr className="time-sum">
                <th scope="row">{t("reports.total")}</th>
                <td className="num num-end">{formatHours(grouping === "week" ? rows.reduce((a, r) => a + r.minutes, 0) : totals.minutes)}</td>
                <td className="num num-end">{formatHours(grouping === "week" ? rows.reduce((a, r) => a + r.billable, 0) : totals.billable)}</td>
                <td className="num num-end">{formatHours(grouping === "week" ? rows.reduce((a, r) => a + r.billed, 0) : totals.billed)}</td>
                <td className="num num-end">{formatHours(grouping === "week" ? rows.reduce((a, r) => a + r.open, 0) : totals.open)}</td>
              </tr>
            ) : null}
          </DataTable>

          {weeks.length > 1 ? (
            <section className="section-card" aria-labelledby="time-chart-title">
              <h2 id="time-chart-title" className="section-title">{t("reports.chartTitle")}</h2>
              <div className="time-chart" role="img" aria-label={t("reports.chartLabel", { count: weeks.length, max: formatHours(maxWeek) })}>
                {weeks.map((week) => (
                  <div key={week.monday} className="time-chart-col">
                    <span className="time-chart-value num" aria-hidden="true">{formatHours(week.minutes)}</span>
                    <span className="time-chart-bar" style={{ height: `${Math.round((week.minutes / maxWeek) * 100)}%` }} />
                    <span className="time-chart-label num">{t("approvals.weekShort", { week: isoWeek(week.monday) })}</span>
                  </div>
                ))}
              </div>
              <details className="time-chart-table">
                <summary>{t("reports.chartTable")}</summary>
                <DataTable density="compact" columns={[{ key: "week", label: t("reports.groups.week") }, { key: "hours", label: t("reports.colHours"), numeric: true }]}>
                  {weeks.map((week) => (
                    <tr key={week.monday}>
                      <td>{t("approvals.weekShort", { week: isoWeek(week.monday) })} · {formatDate(week.monday)}</td>
                      <td className="num num-end">{formatHours(week.minutes)}</td>
                    </tr>
                  ))}
                </DataTable>
              </details>
            </section>
          ) : null}
          <p className="field-help">{t("reports.roundedNote")}</p>
        </>
      )}

      {csvOpen ? (
        <ProtectedExportModal
          open
          title={t("reports.csvTitle")}
          description={t("reports.csvText")}
          path="/api/time/export"
          fallbackFilename="zeiterfassung.zip"
          extraBody={{ ...filterBody, format: "csv", encryption: "zip" }}
          onClose={() => setCsvOpen(false)}
          onDone={() => setCsvOpen(false)}
        />
      ) : null}
      {pdfOpen ? (
        <TimesheetDialog
          span={span}
          projectId={projectId}
          projects={base.projects}
          personId={seesOthers ? personId : null}
          people={people}
          seesOthers={seesOthers}
          onClose={() => setPdfOpen(false)}
        />
      ) : null}
    </div>
  );
}

function TimesheetDialog({ span, projectId, projects, personId, people, seesOthers, onClose }: {
  span: { from: string; to: string }; projectId: string | null; projects: { id: string; number: number; title: string }[];
  personId: string | null; people: { id: string; name: string }[]; seesOthers: boolean; onClose: () => void;
}) {
  const t = useTranslations("time");
  const [mode, setMode] = useState<"project" | "person">(projectId || !seesOthers ? "project" : "person");
  const [project, setProject] = useState<string | null>(projectId);
  const [person, setPerson] = useState<string | null>(personId);
  const [from, setFrom] = useState(span.from);
  const [to, setTo] = useState(span.to);
  const [texts, setTexts] = useState(true);
  const [persons, setPersons] = useState(true);
  const [signatures, setSignatures] = useState(false);
  const valid = Boolean(from && to && to >= from) && (mode === "project" ? Boolean(project) : !seesOthers || Boolean(person));

  const body = {
    date_from: from, date_to: to, with_texts: texts, with_persons: persons, with_signatures: signatures,
    ...(mode === "project" ? { project_id: project, ...(seesOthers ? {} : { mine: true }) } : seesOthers ? { person_id: person } : { mine: true }),
  };

  return (
    <Modal
      open
      size="s"
      title={t("reports.timesheetTitle")}
      description={t("reports.timesheetText")}
      onClose={onClose}
    >
      <div className="grid">
        <SegmentedControl
          options={[{ value: "project", label: t("reports.perProject") }, { value: "person", label: seesOthers ? t("reports.perPerson") : t("reports.mine") }]}
          value={mode}
          onChange={setMode}
          aria-label={t("reports.timesheetFor")}
        />
        {mode === "project" ? (
          <label className="field-stack">
            <span className="field-label">{t("approvals.project")}</span>
            <SearchableSelect options={projects} getId={(o) => o.id} getLabel={(o) => `${o.number} · ${o.title}`} value={project} onChange={(o) => setProject(o?.id ?? null)} />
          </label>
        ) : seesOthers ? (
          <label className="field-stack">
            <span className="field-label">{t("approvals.person")}</span>
            <SearchableSelect options={people} getId={(o) => o.id} getLabel={(o) => o.name} value={person} onChange={(o) => setPerson(o?.id ?? null)} />
          </label>
        ) : null}
        <div className="two-col">
          <label className="field-stack">
            <span className="field-label">{t("reports.from")}</span>
            <DateInput value={from} onChange={setFrom} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("reports.to")}</span>
            <DateInput value={to} onChange={setTo} min={from} />
          </label>
        </div>
        <Switch checked={texts} onChange={setTexts} label={t("reports.withTexts")} />
        <Switch checked={persons} onChange={setPersons} label={t("reports.withPersons")} />
        <Switch checked={signatures} onChange={setSignatures} label={t("reports.withSignatures")} />
        <p className="field-help">{t("reports.timesheetHint")}</p>
        {valid ? (
          <ProtectedExportForm
            path="/api/time/timesheet.pdf"
            fallbackFilename={`${t("reports.timesheetFile")}.zip`}
            extraBody={body}
            submitLabel={t("reports.download")}
            onDone={onClose}
            onCancel={onClose}
          />
        ) : null}
      </div>
    </Modal>
  );
}
