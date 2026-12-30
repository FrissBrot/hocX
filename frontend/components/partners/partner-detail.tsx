"use client";

import type { Route } from "next";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { LockedField } from "@/components/ui/locked-field";
import { ProtectedExportModal } from "@/components/ui/protected-export-modal";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { Tabs } from "@/components/ui/tabs";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, requestStepUp } from "@/lib/api/client";
import { formatDate, formatDateRange } from "@/lib/utils/format";
import { projectNumber } from "@/components/projects/project-labels";

import { PartnerArchiveDialog } from "./partner-archive-dialog";
import { PartnerContactsPanel, PartnerPrimaryContactCard } from "./partner-contacts-card";
import { PartnerCreditsCard, PartnerInvoicesCard, PartnerReminderBlockCard } from "./partner-finance-cards";
import { PartnerFormModal } from "./partner-form-modal";
import { PartnerHistoryPanel, PartnerRecentCard } from "./partner-history-card";
import { PayerLinksCard } from "./payer-links-card";
import {
  IBAN_ROLES, PARTNER_ROLES, type PartnerAccess, type PartnerContact, type PartnerNote, type PartnerRead, type PartnerRole, type PartnerSummary,
} from "./partner-types";
import { KindIcon, PartnerCard, RoleBadges, useMoney, usePartnerError } from "./partner-ui";

type ProjectItem = { id: string; number: number; title: string; status: string; start_date: string | null; end_date: string | null; archived: boolean };
type TabId = "overview" | "contacts" | "projects" | "invoices" | "history";
const SHOWN = 3;

function Icon({ path }: { path: string }) {
  return (
    <svg width={16} height={16} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d={path} />
    </svg>
  );
}

const ADDRESS_ICON = "M12 21s-6.5-5.6-6.5-11A6.5 6.5 0 0112 3.5 6.5 6.5 0 0118.5 10c0 5.4-6.5 11-6.5 11zM12 12.5a2.5 2.5 0 100-5 2.5 2.5 0 000 5z";
const ROLES_ICON = "M4 6h16M4 12h16M4 18h10";
const PROJECT_ICON = "M3.5 7.5h17v12h-17zM8.5 7.5V5h7v2.5";
const NOTE_ICON = "M5 4h14v16H5zM8.5 9h7M8.5 12.5h7M8.5 16h4";
const SUPPLIER_ICON = "M3.5 7h12v9h-12zM15.5 10h3.5l1.5 2.5V16h-5M7 18.5a1.5 1.5 0 100-3 1.5 1.5 0 000 3zM17 18.5a1.5 1.5 0 100-3 1.5 1.5 0 000 3z";

type Props = {
  initialPartner: PartnerRead;
  initialSummary: PartnerSummary | null;
  access: PartnerAccess;
};

function period(project: ProjectItem): string | null {
  if (!project.start_date && !project.end_date) return null;
  return formatDateRange(project.start_date, project.end_date);
}

/** Detailseite eines Geschäftspartners mit Kundenakte (Mockups Nr. 52 und 71): Kopf wie die Personenseite,
 * darunter Reiter Übersicht, Ansprechpersonen (nur Firmen), Projekte, Rechnungen und Verlauf. Die Übersicht
 * zeigt Kennzahlen, Adresse und Kontakt (Privatadresse geschützt), Rollen, Hauptkontakt, Zuletzt, «Zahlt für»,
 * Rechnungen, Guthaben, Mahnsperre, Lieferantenrechnungen und Projekte. */
export function PartnerDetail({ initialPartner, initialSummary, access }: Props) {
  const t = useTranslations("partners");
  const router = useRouter();
  const errorText = usePartnerError();
  const showToast = useToast();
  const confirm = useConfirm();
  const money = useMoney();
  const [partner, setPartner] = useState(initialPartner);
  const [summary, setSummary] = useState(initialSummary);
  const [tab, setTab] = useState<TabId>("overview");
  const [editOpen, setEditOpen] = useState(false);
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [rolesBusy, setRolesBusy] = useState(false);
  const [stepUpFailed, setStepUpFailed] = useState(false);
  const [projects, setProjects] = useState<ProjectItem[] | null>(null);
  const [contacts, setContacts] = useState<PartnerContact[] | null>(null);
  const [contactsFailed, setContactsFailed] = useState(false);
  const [notes, setNotes] = useState<PartnerNote[] | null>(null);
  const [notesFailed, setNotesFailed] = useState(false);

  const path = `/api/partners/${encodeURIComponent(partner.id)}`;
  const anonymized = partner.anonymized_at !== null;
  const readOnly = partner.status === "archived" || anonymized;
  const canEdit = access.manage && !readOnly;
  const isOrganization = partner.kind === "organization";

  const reloadPartner = useCallback(async () => {
    const fresh = await browserApiFetch<PartnerRead>(path);
    setPartner(fresh);
    return fresh;
  }, [path]);
  const reloadSummary = useCallback(async () => {
    try { setSummary(await browserApiFetch<PartnerSummary>(`${path}/summary`)); } catch { /* Karte bleibt beim alten Stand */ }
  }, [path]);
  const loadContacts = useCallback(async () => {
    setContactsFailed(false);
    try { setContacts(await browserApiFetch<PartnerContact[]>(`${path}/contacts`)); } catch { setContactsFailed(true); }
  }, [path]);
  const loadNotes = useCallback(async () => {
    setNotesFailed(false);
    try { setNotes(await browserApiFetch<PartnerNote[]>(`${path}/notes`)); } catch { setNotesFailed(true); }
  }, [path]);

  useEffect(() => {
    if (!access.projects) return;
    browserApiFetch<{ items: ProjectItem[] }>(`/api/projects?partner_id=${encodeURIComponent(partner.id)}&archived=all&limit=50`)
      .then((result) => setProjects(result.items))
      .catch(() => setProjects([]));
  }, [access.projects, partner.id]);
  useEffect(() => { if (isOrganization && !anonymized) void loadContacts(); }, [isOrganization, anonymized, loadContacts]);
  useEffect(() => { if (!anonymized) void loadNotes(); }, [anonymized, loadNotes]);

  async function confirmFactor() {
    if (!(await requestStepUp(t("protected.stepUpDescription")))) return;
    const fresh = await reloadPartner().catch(() => null);
    setStepUpFailed(Boolean(fresh?.private_hidden));
  }

  async function toggleRole(role: PartnerRole, on: boolean) {
    const roles = on ? [...partner.roles, role] : partner.roles.filter((r) => r !== role);
    // Rolle mit IBAN entfernen: zuerst die IBAN leeren (Regel der Datenbank), dann die Rolle
    const dropsIban = !on && IBAN_ROLES.includes(role) && Boolean(partner.iban) && !roles.some((r) => IBAN_ROLES.includes(r));
    if (dropsIban && !(await confirm({ message: t("rolesCard.ibanRemoved"), confirmLabel: t("rolesCard.removeRole") }))) return;
    setRolesBusy(true);
    try {
      let current = partner;
      if (dropsIban) {
        current = await browserApiFetch<PartnerRead>(path, { method: "PUT", body: JSON.stringify({ iban: null, lock_version: partner.lock_version }) });
      }
      const saved = await browserApiFetch<PartnerRead>(`${path}/roles`, { method: "PUT", body: JSON.stringify({ roles }) });
      setPartner({ ...saved, lock_version: Math.max(saved.lock_version, current.lock_version) });
      showToast(t("rolesCard.saved"), "success");
    } catch (err) {
      showToast(errorText(err), "error");
    } finally {
      setRolesBusy(false);
    }
  }

  async function restore() {
    try {
      setPartner(await browserApiFetch<PartnerRead>(`${path}/restore`, { method: "POST" }));
      showToast(t("archive.restored"), "success");
    } catch (err) {
      showToast(errorText(err), "error");
    }
  }

  async function anonymize() {
    if (!(await confirm({ message: t("anonymize.question", { name: partner.display_name }), tone: "danger", confirmLabel: t("anonymize.confirm") }))) return;
    try {
      setPartner(await browserApiFetch<PartnerRead>(`${path}/anonymize`, { method: "POST", stepUpDescription: t("anonymize.stepUp") }));
      showToast(t("anonymize.done"), "success");
    } catch (err) {
      showToast(errorText(err), "error");
    }
  }

  async function remove() {
    if (!(await confirm({ message: t("delete.question", { name: partner.display_name }), tone: "danger" }))) return;
    try {
      await browserApiFetch(path, { method: "DELETE" });
      showToast(t("delete.done"), "success");
      router.push("/partners");
    } catch (err) {
      showToast(errorText(err), "error");
    }
  }

  const archived = partner.status === "archived" && !anonymized;
  const menuItems = [
    ...(access.dataExport && !partner.member_id && !anonymized ? [{ label: t("actions.export"), onClick: () => setExportOpen(true) }] : []),
    ...(access.manage && !anonymized && !archived ? [{ label: t("actions.archive"), onClick: () => setArchiveOpen(true) }] : []),
    ...(access.manage && !anonymized && !partner.member_id
      ? [{ label: t("actions.anonymize"), onClick: () => void anonymize(), danger: true, separatorBefore: true }]
      : []),
    ...(access.manage && summary?.can_delete ? [{ label: t("actions.delete"), onClick: () => void remove(), danger: true }] : []),
  ];

  const isDebtor = partner.roles.includes("debtor");
  const showsPayer = isDebtor && access.financeRead && !anonymized;
  const finance = summary?.finance ?? null;
  const activeContacts = (contacts ?? []).filter((c) => !c.archived_at && !c.anonymized_at);
  const primary = activeContacts.find((c) => c.is_primary) ?? null;
  const activeProjects = (projects ?? []).filter((p) => p.status === "active" || p.status === "planned" || p.status === "paused");
  const closedProjects = (projects ?? []).length - activeProjects.length;

  // Untertitel im Kopf: Art · Ort (Firma) · Herkunft
  const placeLine = isOrganization ? [partner.postal_code, partner.town].filter(Boolean).join(" ") : "";
  let sourceLine = t("detail.subManual", { date: formatDate(partner.created_at) });
  if (partner.member_id) sourceLine = t("detail.subMember");
  else if (partner.source === "hitobito") sourceLine = t("detail.subManaged");
  else if (partner.source === "invoice_history") sourceLine = t("detail.subFromInvoice", { date: formatDate(partner.created_at) });
  const subtitle = [t(`kind.${partner.kind}`), placeLine, anonymized ? "" : sourceLine].filter(Boolean).join(" · ");

  const dash = <span className="muted">–</span>;
  const countryLabel = partner.country && partner.country !== "CH" ? partner.country : partner.country === "CH" ? t("detail.countryCH") : null;
  const factRows = (
    <dl className="pp-dl">
      {partner.member_id ? (
        <div><dt>{t("fields.name")}</dt><dd>{partner.display_name}</dd></div>
      ) : null}
      {partner.address_extra ? <div><dt>{t("fields.addressExtra")}</dt><dd>{partner.address_extra}</dd></div> : null}
      <div>
        <dt>{t("fields.street")}</dt>
        <dd>{[partner.street, partner.building_number].filter(Boolean).join(" ") || dash}</dd>
      </div>
      <div>
        <dt>{t("detail.postalTown")}</dt>
        <dd>{[partner.postal_code, partner.town].filter(Boolean).join(" ") || dash}</dd>
      </div>
      {countryLabel ? <div><dt>{t("fields.country")}</dt><dd>{countryLabel}</dd></div> : null}
      <div>
        <dt>{t("fields.email")}</dt>
        <dd>{partner.email ? <a href={`mailto:${partner.email}`} className="partner-link">{partner.email}</a> : dash}</dd>
      </div>
      <div>
        <dt>{t("fields.language")}</dt>
        <dd>{partner.language ? t(`languages.${partner.language}`) : dash}</dd>
      </div>
    </dl>
  );

  let addressBody: React.ReactNode = factRows;
  if (partner.private_hidden) {
    addressBody = access.contactDetails ? (
      <StatusBanner
        tone="info"
        title={t("protected.mfaTitle")}
        message={stepUpFailed ? t("protected.mfaStillMissing") : t("protected.mfaHint")}
        testId="partner-address-mfa"
        actions={<button type="button" className="button-secondary" onClick={() => void confirmFactor()}>{t("protected.mfaConfirm")}</button>}
      />
    ) : (
      <>
        <LockedField label={t("fields.address")} value={partner.has_address ? t("protected.present") : t("protected.absent")} reasonId="partner-private-reason" testId="partner-address-locked" />
        <p className="field-help" id="partner-private-reason">{t("protected.noRight")}</p>
      </>
    );
  }

  const addressCard = (
    <PartnerCard
      id="partner-address"
      icon={<Icon path={ADDRESS_ICON} />}
      title={t(partner.kind === "person" ? "detail.addressTitlePerson" : "detail.addressTitle")}
      testId="partner-address"
      actions={canEdit && !partner.member_id ? (
        <button type="button" className="button-ghost" onClick={() => setEditOpen(true)}>{t("actions.edit")}</button>
      ) : null}
    >
      {partner.member_id ? (
        <StatusBanner
          tone="info"
          title={t("detail.memberHint")}
          message={t("detail.memberHintBody")}
          actions={access.participants ? <Link href={`/participants/${partner.member_id}`} className="button-secondary">{t("detail.memberLink")}</Link> : null}
        />
      ) : null}
      {addressBody}
      {partner.source === "hitobito" && !partner.member_id && !partner.private_hidden ? (
        <p className="field-help partner-lock-row">{t("detail.managedHint")}</p>
      ) : null}
    </PartnerCard>
  );

  const rolesCard = (
    <PartnerCard id="partner-roles" icon={<Icon path={ROLES_ICON} />} title={t("rolesCard.title")} testId="partner-roles">
      <div className="partner-role-switches">
        {PARTNER_ROLES.map((role) => (
          <Switch
            key={role}
            checked={partner.roles.includes(role)}
            disabled={!canEdit || rolesBusy}
            onChange={(on) => void toggleRole(role, on)}
            label={t(`roles.${role}`)}
            help={t(`roles.${role}Help`)}
          />
        ))}
      </div>
      {partner.roles.some((r) => IBAN_ROLES.includes(r)) ? (
        partner.iban ? (
          <dl className="pp-dl"><div><dt>{t("fields.iban")}</dt><dd className="num">{partner.iban}</dd></div></dl>
        ) : canEdit && !partner.private_hidden ? (
          <p className="field-help">{t("rolesCard.ibanMissing")}</p>
        ) : null
      ) : null}
    </PartnerCard>
  );

  const projectRows = (list: ProjectItem[]) => (
    <ul className="partner-rows">
      {list.map((project) => (
        <li key={project.id} className="partner-row">
          <span className="partner-contact-main">
            <Link href={`/projects/${project.id}` as Route} className="partner-link">{project.title}</Link>
            <span className="partner-name-sub num">{projectNumber(project.number)}</span>
          </span>
          <Badge variant={project.status === "active" ? "success" : project.status === "planned" ? "info" : "neutral"}>{t(`projects.status.${project.status}`)}</Badge>
        </li>
      ))}
    </ul>
  );

  const projectsCard = access.projects ? (
    <PartnerCard
      id="partner-projects"
      icon={<Icon path={PROJECT_ICON} />}
      title={t("projects.title")}
      testId="partner-projects"
      actions={(projects ?? []).length > SHOWN ? (
        <button type="button" className="button-ghost" onClick={() => setTab("projects")}>{t("projects.showAll", { count: (projects ?? []).length })}</button>
      ) : null}
    >
      {projects === null ? <p className="muted">{t("form.loading")}</p> : projects.length === 0 ? (
        <p className="muted">{t("projects.empty")}</p>
      ) : projectRows(projects.slice(0, SHOWN))}
    </PartnerCard>
  ) : null;

  const suppliersCard = summary?.suppliers && (partner.roles.includes("supplier") || partner.roles.includes("creditor") || summary.suppliers.total > 0) ? (
    <PartnerCard id="partner-suppliers" icon={<Icon path={SUPPLIER_ICON} />} title={t("suppliers.title")}>
      <p>{t("suppliers.summary", { open: summary.suppliers.open_count, total: summary.suppliers.total })}</p>
      <Link href="/finances/supplier-invoices" className="partner-link">{t("suppliers.open")}</Link>
    </PartnerCard>
  ) : null;

  const showKpis = !anonymized && ((access.projects && (projects ?? []).length > 0) || (finance !== null && finance.invoice_total > 0));
  const overview = (
    <div className="grid partner-overview">
      {showKpis ? (
        <section className="partner-kpis" aria-label={t("detail.kpisLabel")}>
          {access.projects ? (
            <StatTile label={t("detail.kpiProjects")} value={<span className="num">{activeProjects.length}</span>} hint={t("detail.kpiProjectsClosed", { count: closedProjects })} />
          ) : null}
          {finance ? (
            <StatTile label={t("detail.kpiOpen")} value={<span className="num">{money(finance.open_rappen, finance.currency)}</span>} hint={t("detail.kpiOpenCount", { count: finance.open_count })} />
          ) : null}
        </section>
      ) : null}
      <div className="pp-grid">
        <div className="pp-col">
          {addressCard}
          {finance ? <PartnerInvoicesCard finance={finance} onShowAll={() => setTab("invoices")} /> : null}
          {suppliersCard}
          {rolesCard}
          {partner.note ? (
            <PartnerCard id="partner-note" icon={<Icon path={NOTE_ICON} />} title={t("fields.note")}>
              <p className="partner-note">{partner.note}</p>
            </PartnerCard>
          ) : null}
        </div>
        <div className="pp-col">
          {primary ? <PartnerPrimaryContactCard contact={primary} /> : null}
          {showsPayer ? (
            <PayerLinksCard
              partner={{ id: partner.id, name: partner.display_name, archived: readOnly }}
              canWrite={access.financeManage}
              onChanged={() => void reloadSummary()}
            />
          ) : null}
          {finance ? <PartnerCreditsCard finance={finance} /> : null}
          {finance && isDebtor ? (
            <PartnerReminderBlockCard
              partnerId={partner.id}
              finance={finance}
              canWrite={access.financeManage && access.manage && !anonymized}
              onChanged={(reason, until) => setSummary((s) => (s?.finance ? { ...s, finance: { ...s.finance, reminder_block_reason: reason, reminder_block_until: until } } : s))}
            />
          ) : null}
          {projectsCard}
          {!anonymized ? <PartnerRecentCard notes={notes} invoices={finance?.invoices ?? null} onOpenHistory={() => setTab("history")} /> : null}
        </div>
      </div>
    </div>
  );

  const projectsPanel = (
    <section className="partner-tab-panel" aria-labelledby="partner-projects-tab-title">
      <h2 id="partner-projects-tab-title" className="partner-tab-title">{t("projects.title")}</h2>
      {projects === null ? <p className="muted">{t("form.loading")}</p> : projects.length === 0 ? (
        <EmptyState title={t("projects.emptyTitle")} description={t("projects.empty")} />
      ) : (
        <>
          <div className="partners-table">
            <DataTable columns={[t("columns.number"), t("projects.columnTitle"), t("projects.columnPeriod"), t("columns.status")]} emptyMessage={t("projects.empty")}>
              {projects.map((project) => (
                <tr key={project.id} className={project.archived ? "partner-row-dim" : undefined}>
                  <td className="num">{projectNumber(project.number)}</td>
                  <td><Link href={`/projects/${project.id}` as Route} className="partner-link">{project.title}</Link></td>
                  <td className="num">{period(project) ?? dash}</td>
                  <td><Badge variant={project.status === "active" ? "success" : project.status === "planned" ? "info" : "neutral"}>{t(`projects.status.${project.status}`)}</Badge></td>
                </tr>
              ))}
            </DataTable>
          </div>
          <div className="partners-cards">{projectRows(projects)}</div>
        </>
      )}
    </section>
  );

  const tabs = [
    { id: "overview", label: t("detail.tabOverview"), content: overview },
    ...(isOrganization && !anonymized ? [{
      id: "contacts", label: t("contacts.title"), count: activeContacts.length || null,
      content: (
        <PartnerContactsPanel
          partnerId={partner.id}
          partnerName={partner.display_name}
          items={contacts}
          failed={contactsFailed}
          onReload={() => void loadContacts()}
          canWrite={canEdit}
          canExport={access.dataExport}
        />
      ),
    }] : []),
    ...(access.projects ? [{ id: "projects", label: t("projects.title"), count: (projects ?? []).length || null, content: projectsPanel }] : []),
    ...(finance ? [{ id: "invoices", label: t("invoices.title"), count: finance.invoice_total || null, content: <PartnerInvoicesCard finance={finance} full /> }] : []),
    ...(!anonymized ? [{
      id: "history", label: t("history.title"),
      content: (
        <PartnerHistoryPanel
          partnerId={partner.id}
          notes={notes}
          failed={notesFailed}
          onReload={() => void loadNotes()}
          onNotesChange={setNotes}
          canWrite={access.manage}
          invoices={finance?.invoices ?? null}
        />
      ),
    }] : []),
  ];

  return (
    <div className="grid partner-detail" id="partner-top">
      <Link href="/partners" className="partner-back-link">{t("detail.back")}</Link>

      <header className="pp-hero partner-hero">
        <span className="partner-hero-icon" aria-hidden="true"><KindIcon kind={partner.kind} /></span>
        <div className="pp-hero-text">
          <div className="pp-hero-name">
            <h1 className="pp-hero-title">{anonymized ? t("anonymizedName") : partner.display_name}</h1>
          </div>
          <div className="pp-chips">
            <Badge variant="neutral">{t("numberLabel", { number: String(partner.number).padStart(4, "0") })}</Badge>
            {!anonymized ? <RoleBadges roles={partner.roles} /> : null}
            {anonymized ? <Badge variant="neutral">{t("status.anonymized")}</Badge>
              : archived ? <Badge variant="neutral">{t("status.archived")}</Badge>
                : <Badge variant="success" dot>{t("status.active")}</Badge>}
          </div>
          <p className="partner-name-sub">{subtitle}</p>
        </div>
        <div className="pp-hero-actions">
          {archived && access.manage ? <button type="button" className="button-secondary" onClick={() => void restore()}>{t("actions.restore")}</button> : null}
          {canEdit ? <button type="button" className="button-secondary" onClick={() => setEditOpen(true)} data-help-id="partners.edit">{t("actions.edit")}</button> : null}
          {menuItems.length ? <ActionMenu items={menuItems} ariaLabel={t("actions.more")} /> : null}
        </div>
      </header>

      {anonymized ? (
        <StatusBanner tone="info" title={t("detail.anonymizedTitle", { date: formatDate(partner.anonymized_at as string) })} message={t("detail.anonymizedBody")} />
      ) : archived ? (
        <StatusBanner tone="info" title={t("detail.archivedTitle", { date: partner.archived_at ? formatDate(partner.archived_at) : "" })} message={t("detail.archivedBody")} />
      ) : null}

      <Tabs tabs={tabs} activeId={tab} onChange={(id) => setTab(id as TabId)} />

      <footer className="pp-page-foot">
        <span className="pp-page-foot-meta">
          {t("detail.createdAt", { date: formatDate(partner.created_at) })} · {t("detail.updatedAt", { date: formatDate(partner.updated_at) })}
        </span>
      </footer>

      <PartnerFormModal
        open={editOpen}
        partner={partner}
        contactDetails={access.contactDetails}
        allowMember={false}
        onClose={() => setEditOpen(false)}
        onSaved={(saved) => { setPartner(saved); setEditOpen(false); }}
      />
      {archiveOpen ? (
        <PartnerArchiveDialog
          partnerId={partner.id}
          name={partner.display_name}
          onClose={() => setArchiveOpen(false)}
          onArchived={(saved) => { setArchiveOpen(false); setPartner(saved); }}
        />
      ) : null}
      {exportOpen ? (
        <ProtectedExportModal
          open
          title={t("export.title", { name: partner.display_name })}
          description={t("export.description")}
          path={`${path}/personal-data`}
          fallbackFilename="hocx-partner.zip"
          onClose={() => setExportOpen(false)}
        />
      ) : null}
    </div>
  );
}
