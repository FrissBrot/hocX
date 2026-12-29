"use client";

import type { Route } from "next";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { LockedField } from "@/components/ui/locked-field";
import { ProtectedExportModal } from "@/components/ui/protected-export-modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, requestStepUp } from "@/lib/api/client";
import { formatDate } from "@/lib/utils/format";

import { PartnerArchiveDialog } from "./partner-archive-dialog";
import { PartnerCreditsCard, PartnerInvoicesCard, PartnerReminderBlockCard } from "./partner-finance-cards";
import { PartnerContactsCard } from "./partner-contacts-card";
import { PartnerFormModal } from "./partner-form-modal";
import { PartnerHistoryCard } from "./partner-history-card";
import { PayerLinksCard } from "./payer-links-card";
import { IBAN_ROLES, PARTNER_ROLES, type PartnerAccess, type PartnerRead, type PartnerRole, type PartnerSummary } from "./partner-types";
import { KindIcon, PartnerCard, RoleBadges, SourceBadge, usePartnerError } from "./partner-ui";

type ProjectItem = { id: string; number: number; title: string; status: string; start_date: string | null; end_date: string | null; archived: boolean };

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

/** Detailseite eines Geschäftspartners (Brief Nr. 52): Kopf, Adresse und Kontakt (Privatadresse geschützt),
 * Rollen, «Zahlt für», Rechnungen, Guthaben, Mahnsperre, Lieferantenrechnungen und Projekte. Die
 * Kundenakte (Ansprechpersonen, Verlauf, Nr. 71) dockt als weitere Karten an. */
export function PartnerDetail({ initialPartner, initialSummary, access }: Props) {
  const t = useTranslations("partners");
  const router = useRouter();
  const errorText = usePartnerError();
  const showToast = useToast();
  const confirm = useConfirm();
  const [partner, setPartner] = useState(initialPartner);
  const [summary, setSummary] = useState(initialSummary);
  const [editOpen, setEditOpen] = useState(false);
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [rolesBusy, setRolesBusy] = useState(false);
  const [stepUpFailed, setStepUpFailed] = useState(false);
  const [projects, setProjects] = useState<ProjectItem[] | null>(null);

  const path = `/api/partners/${encodeURIComponent(partner.id)}`;
  const readOnly = partner.status === "archived" || partner.anonymized_at !== null;
  const canEdit = access.manage && !readOnly;

  const reloadPartner = useCallback(async () => {
    const fresh = await browserApiFetch<PartnerRead>(path);
    setPartner(fresh);
    return fresh;
  }, [path]);
  const reloadSummary = useCallback(async () => {
    try { setSummary(await browserApiFetch<PartnerSummary>(`${path}/summary`)); } catch { /* Karte bleibt beim alten Stand */ }
  }, [path]);

  useEffect(() => {
    if (!access.projects) return;
    browserApiFetch<{ items: ProjectItem[] }>(`/api/projects?partner_id=${encodeURIComponent(partner.id)}&archived=all&limit=50`)
      .then((result) => setProjects(result.items))
      .catch(() => setProjects([]));
  }, [access.projects, partner.id]);

  async function confirmFactor() {
    if (!(await requestStepUp(t("protected.stepUpDescription")))) return;
    const fresh = await reloadPartner().catch(() => null);
    setStepUpFailed(Boolean(fresh?.private_hidden));
  }

  async function toggleRole(role: PartnerRole, on: boolean) {
    const roles = on ? [...partner.roles, role] : partner.roles.filter((r) => r !== role);
    // Rolle mit IBAN entfernen: zuerst die IBAN leeren (Regel der Datenbank), dann die Rolle
    if (!on && IBAN_ROLES.includes(role) && partner.iban && !roles.some((r) => IBAN_ROLES.includes(r))) {
      if (!(await confirm({ message: t("rolesCard.ibanRemoved"), confirmLabel: t("rolesCard.removeRole") }))) return;
    }
    setRolesBusy(true);
    try {
      let current = partner;
      if (!on && IBAN_ROLES.includes(role) && partner.iban && !roles.some((r) => IBAN_ROLES.includes(r))) {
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

  const menuItems = [
    ...(access.manage && !partner.anonymized_at
      ? partner.status === "archived"
        ? [{ label: t("actions.restore"), onClick: () => void restore() }]
        : [{ label: t("actions.archive"), onClick: () => setArchiveOpen(true) }]
      : []),
    ...(access.dataExport && !partner.member_id && !partner.anonymized_at ? [{ label: t("actions.export"), onClick: () => setExportOpen(true) }] : []),
    ...(access.manage && !partner.anonymized_at && !partner.member_id
      ? [{ label: t("actions.anonymize"), onClick: () => void anonymize(), danger: true, separatorBefore: true }]
      : []),
    ...(access.manage && summary?.can_delete ? [{ label: t("actions.delete"), onClick: () => void remove(), danger: true }] : []),
  ];

  const isDebtor = partner.roles.includes("debtor");
  const showsPayer = isDebtor && access.financeRead;
  const finance = summary?.finance ?? null;
  const addressLines = [
    partner.address_extra,
    [partner.street, partner.building_number].filter(Boolean).join(" "),
    [partner.postal_code, partner.town].filter(Boolean).join(" "),
    partner.country && partner.country !== "CH" ? partner.country : null,
  ].filter((line): line is string => Boolean(line && line.trim()));

  const factRows = (
    <dl className="pp-dl">
      <div>
        <dt>{t("fields.address")}</dt>
        <dd>{addressLines.length ? <span className="partner-address">{addressLines.map((line) => <span key={line}>{line}</span>)}</span> : <span className="muted">–</span>}</dd>
      </div>
      <div>
        <dt>{t("fields.email")}</dt>
        <dd>{partner.email ? <a href={`mailto:${partner.email}`} className="partner-link">{partner.email}</a> : <span className="muted">–</span>}</dd>
      </div>
      <div>
        <dt>{t("fields.language")}</dt>
        <dd>{partner.language ? t(`languages.${partner.language}`) : <span className="muted">–</span>}</dd>
      </div>
      {partner.iban ? (
        <div>
          <dt>{t("fields.iban")}</dt>
          <dd className="num">{partner.iban}</dd>
        </div>
      ) : null}
    </dl>
  );

  return (
    <div className="grid partner-detail" id="partner-top">
      <Link href="/partners" className="partner-back-link">{t("detail.back")}</Link>

      <header className="pp-hero partner-hero">
        <span className="partner-hero-icon" aria-hidden="true"><KindIcon kind={partner.kind} /></span>
        <div className="pp-hero-text">
          <div className="pp-hero-name">
            <h1 className="pp-hero-title">{partner.anonymized_at ? t("anonymizedName") : partner.display_name}</h1>
          </div>
          <div className="pp-chips">
            <Badge variant="neutral">{t("numberLabel", { number: String(partner.number).padStart(4, "0") })}</Badge>
            <Badge variant="neutral">{t(`kind.${partner.kind}`)}</Badge>
            <RoleBadges roles={partner.roles} />
            {partner.anonymized_at ? <Badge variant="neutral">{t("status.anonymized")}</Badge>
              : partner.status === "archived" ? <Badge variant="warning">{t("status.archived")}</Badge>
                : <Badge variant="success" dot>{t("status.active")}</Badge>}
            <SourceBadge source={partner.source} />
          </div>
        </div>
        <div className="pp-hero-actions">
          {canEdit ? <button type="button" className="button-secondary" onClick={() => setEditOpen(true)} data-help-id="partners.edit">{t("actions.edit")}</button> : null}
          {menuItems.length ? <ActionMenu items={menuItems} ariaLabel={t("actions.more")} /> : null}
        </div>
      </header>

      {partner.anonymized_at ? (
        <StatusBanner tone="info" message={t("detail.anonymizedBanner", { date: formatDate(partner.anonymized_at) })} />
      ) : partner.status === "archived" ? (
        <StatusBanner tone="info" message={t("detail.archivedBanner", { date: partner.archived_at ? formatDate(partner.archived_at) : "" })} />
      ) : null}

      <div className="pp-grid">
        <div className="pp-col">
          <PartnerCard id="partner-address" icon={<Icon path={ADDRESS_ICON} />} title={t("detail.addressTitle")} testId="partner-address">
            {partner.member_id ? (
              <p className="field-help" id="partner-member-reason">
                {t("detail.memberHint")}{" "}
                {access.participants ? <Link href={`/participants/${partner.member_id}`} className="partner-link">{t("detail.memberLink")}</Link> : null}
              </p>
            ) : partner.source === "hitobito" ? (
              <p className="field-help">{t("detail.managedHint")}</p>
            ) : null}
            {partner.private_hidden ? (
              access.contactDetails ? (
                <div className="pp-lock" data-testid="partner-address-mfa">
                  <span className="pp-lock-icon"><Icon path="M6 11h12v9H6zM9 11V8a3 3 0 016 0v3" /></span>
                  <div>
                    <strong>{t("protected.mfaTitle")}</strong>
                    <p role="status">{stepUpFailed ? t("protected.mfaStillMissing") : t("protected.mfaHint")}</p>
                  </div>
                  <button type="button" className="button-secondary" onClick={() => void confirmFactor()}>{t("protected.mfaConfirm")}</button>
                </div>
              ) : (
                <>
                  <LockedField label={t("fields.address")} value={partner.has_address ? t("protected.present") : t("protected.absent")} reasonId="partner-private-reason" testId="partner-address-locked" />
                  <p className="field-help" id="partner-private-reason">{t("protected.noRight")}</p>
                </>
              )
            ) : factRows}
          </PartnerCard>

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
            {canEdit && partner.roles.some((r) => IBAN_ROLES.includes(r)) && !partner.iban && !partner.private_hidden ? (
              <p className="field-help">{t("rolesCard.ibanMissing")}</p>
            ) : null}
          </PartnerCard>

          {partner.kind === "organization" && !partner.anonymized_at ? (
            <PartnerContactsCard partnerId={partner.id} canWrite={canEdit} canExport={access.dataExport} />
          ) : null}

          {!partner.anonymized_at ? (
            <PartnerHistoryCard partnerId={partner.id} canWrite={access.manage} invoices={finance?.invoices ?? null} />
          ) : null}

          {partner.note ? (
            <PartnerCard id="partner-note" icon={<Icon path={NOTE_ICON} />} title={t("fields.note")}>
              <p className="partner-note">{partner.note}</p>
            </PartnerCard>
          ) : null}
        </div>

        <div className="pp-col">
          {showsPayer ? (
            <PayerLinksCard
              partner={{ id: partner.id, name: partner.display_name, archived: readOnly }}
              canWrite={access.financeManage}
              onChanged={() => void reloadSummary()}
            />
          ) : null}
          {finance ? <PartnerInvoicesCard finance={finance} /> : null}
          {finance ? <PartnerCreditsCard finance={finance} /> : null}
          {finance && isDebtor ? (
            <PartnerReminderBlockCard
              partnerId={partner.id}
              finance={finance}
              canWrite={access.financeManage && access.manage && !partner.anonymized_at}
              onChanged={(reason, until) => setSummary((s) => (s?.finance ? { ...s, finance: { ...s.finance, reminder_block_reason: reason, reminder_block_until: until } } : s))}
            />
          ) : null}
          {summary?.suppliers && (partner.roles.includes("supplier") || partner.roles.includes("creditor") || summary.suppliers.total > 0) ? (
            <PartnerCard id="partner-suppliers" icon={<Icon path={SUPPLIER_ICON} />} title={t("suppliers.title")}>
              <p>{t("suppliers.summary", { open: summary.suppliers.open_count, total: summary.suppliers.total })}</p>
              <Link href="/finances/supplier-invoices" className="partner-link">{t("suppliers.open")}</Link>
            </PartnerCard>
          ) : null}
          {access.projects ? (
            <PartnerCard id="partner-projects" icon={<Icon path={PROJECT_ICON} />} title={t("projects.title")} testId="partner-projects">
              {projects === null ? <p className="muted">{t("form.loading")}</p> : projects.length === 0 ? (
                <p className="muted">{t("projects.empty")}</p>
              ) : (
                <ul className="partner-rows">
                  {projects.map((project) => (
                    <li key={project.id} className="partner-row">
                      <span className="partner-row-main">
                        <Link href={`/projects/${project.id}` as Route} className="partner-link">{project.title}</Link>
                        <Badge variant={project.status === "active" ? "success" : "neutral"}>{t(`projects.status.${project.status}`)}</Badge>
                      </span>
                      <span className="muted num">{project.start_date ? formatDate(project.start_date) : ""}</span>
                    </li>
                  ))}
                </ul>
              )}
            </PartnerCard>
          ) : null}
        </div>
      </div>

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
