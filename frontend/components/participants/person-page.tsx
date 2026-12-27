"use client";

import { FormEvent, ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";

import { LockedField } from "@/components/ui/locked-field";
import { HitobitoManagedNotice, hitobitoManaged, isHitobitoManaged } from "@/components/participants/hitobito-managed-notice";
import { MfaAdminModal } from "@/components/security/mfa-admin-modal";
import { mfaState, rolesNeedMfa } from "@/components/users/access-helpers";
import { AccessPreviewModal } from "@/components/users/access-preview-modal";
import { PersonCard, PersonIcon } from "@/components/participants/person-card";
import { RoleSidePanel } from "@/components/users/role-side-panel";
import { ActionMenu, type ActionMenuItem } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DateInput } from "@/components/ui/date-input";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { ProtectedExportModal } from "@/components/ui/protected-export-modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { roleName } from "@/lib/permissions";
import { HitobitoEmailSuggestion } from "@/components/participants/hitobito-email-suggestion";
import { apiErrorMessage } from "@/lib/api/error-message";
import { avatarTone, participantInitials } from "@/lib/utils/avatar";
import { formatDate, formatDateTime } from "@/lib/utils/format";
import { swissDateToday } from "@/lib/utils/participant-membership";
import type { FineTariffGroup, ParticipantInvite, ParticipantSummary, RoleRead, TemplateSummary, UserMfaOverview } from "@/types/api";
import { hitobitoSourceName } from "@/lib/integrations/hitobito-source";

export type PersonPermissions = {
  // Login, Rollen, MFA: access.manage
  access: boolean;
  // Tarif sehen (finances.read) bzw. ändern (finances.manage)
  financeRead: boolean;
  financeManage: boolean;
  // Datenauskunft (data.export)
  dataExport: boolean;
  // Verknüpfung mit hitobito aufheben (integrations.manage + participants.manage, wie die Verbindung)
  integrations?: boolean;
  // Vorlagen (Anwesenheitslisten) sehen: meetings.read; ohne Recht Hinweis statt «Noch keine Vorlagen» (A-11)
  templates?: boolean;
  // Kontaktdaten (1.17): Adresse, Telefon, Geburtsdatum ansehen (participants.contact_details, MFA);
  // bearbeiten zusätzlich mit participants.manage
  contactDetails?: boolean;
  contactEdit?: boolean;
};

type AccessSectionComponent = typeof import("@/components/participants/person-access-section").PersonAccessSection;
type ContactSectionComponent = typeof import("@/components/participants/person-contact-section").PersonContactSection;

type Props = {
  initialPerson: ParticipantSummary;
  templates: TemplateSummary[];
  initialTemplateIds: string[];
  roles: RoleRead[];
  tariffs: FineTariffGroup[];
  initialInvite: ParticipantInvite | null;
  initialMfa: UserMfaOverview | null;
  permissions: PersonPermissions;
  actorPermissions: string[];
  actorAssignedOnly?: string[];
  enabledFeatures: string[];
  ownUserId: string | null;
  tenantRequiresMfa: boolean;
  /** «Funktionen und Zuweisungen» (1.17, P3): serverseitig gerendert, kein JS im Bundle */
  assignmentsSection?: ReactNode;
  /** «Rechnungen gehen an» (1.19 Zahler-Zuordnung): nur mit Finanz- und Partnerrecht, sonst leer */
  payerSection?: ReactNode;
};

type Draft = {
  first_name: string;
  last_name: string;
  display_name: string;
  email: string;
  joined_at: string;
  left_at: string;
  is_active: boolean;
  notify_without_login: boolean;
  template_ids: string[];
  tariff_id: string;
  role_ids: string[];
  // Ablaufdatum je Rolle (public_id -> «YYYY-MM-DD» oder leer = unbefristet), 1.18 Paket 7.
  role_expirations: Record<string, string>;
};

/** ISO-Zeitpunkt der Zuweisung -> lokales Datum «YYYY-MM-DD» (leer = unbefristet). */
function expiryDateOf(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** Lokales Datum «YYYY-MM-DD» -> ISO am Tagesende (die Zuweisung gilt bis zum Ende dieses Tages). */
function expiryToIso(date: string): string | null {
  if (!date) return null;
  const [y, m, d] = date.split("-").map(Number);
  if (!y || !m || !d) return null;
  return new Date(y, m - 1, d, 23, 59, 59).toISOString();
}

function sameExpiry(a: Record<string, string>, b: Record<string, string>): boolean { // i18n-ok: TypeScript-Generics, kein UI-Text
  const keys = new Set([...Object.keys(a), ...Object.keys(b)]);
  for (const key of keys) if ((a[key] ?? "") !== (b[key] ?? "")) return false;
  return true;
}

function draftOf(person: ParticipantSummary, templateIds: string[]): Draft {
  return {
    first_name: person.first_name ?? "",
    last_name: person.last_name ?? "",
    display_name: person.display_name,
    email: person.email ?? "",
    joined_at: person.joined_at ?? "",
    left_at: person.left_at ?? "",
    is_active: person.is_active,
    notify_without_login: Boolean(person.notify_without_login),
    template_ids: [...templateIds].sort(),
    tariff_id: person.tariff_id ?? "",
    role_ids: (person.roles ?? []).map((role) => role.id).sort(),
    role_expirations: Object.fromEntries(
      (person.roles ?? []).filter((role) => role.expires_at).map((role) => [role.id, expiryDateOf(role.expires_at)]),
    ),
  };
}

const sameList = (a: string[], b: string[]) => a.length === b.length && [...a].sort().every((value, index) => value === [...b].sort()[index]);

/** Geänderte Felder des Entwurfs (für «N ungespeicherte Änderungen») */
function changedKeys(draft: Draft, saved: Draft): (keyof Draft)[] {
  return (Object.keys(draft) as (keyof Draft)[]).filter((key) => {
    const a = draft[key];
    const b = saved[key];
    if (key === "role_expirations") return !sameExpiry(a as Record<string, string>, b as Record<string, string>); // i18n-ok: TypeScript-Generics, kein UI-Text
    return Array.isArray(a) && Array.isArray(b) ? !sameList(a, b) : a !== b;
  });
}

type CardKey = "person" | "membership" | "tariff";
type SaveKey = CardKey | "roles";

/** Felder je Karte: jede Karte speichert nur ihre eigenen (gleiche PATCH-Aufrufe, nur Teilmengen) */
const GROUPS: Record<SaveKey, (keyof Draft)[]> = {
  person: ["first_name", "last_name", "display_name", "email", "notify_without_login"],
  membership: ["is_active", "joined_at", "left_at", "template_ids"],
  tariff: ["tariff_id"],
  roles: ["role_ids", "role_expirations"],
};

function todayIso(): string {
  return swissDateToday();
}

// Wie lange «✓ Gespeichert» in der Leiste stehen bleibt
const SAVED_NOTICE_MS = 2500;
// Ab so vielen Tarifen eine Liste statt Karten
const TARIFF_LIST_FROM = 5;

/** Personenseite /participants/[id] (Design «hocX Mitglied Profil»): Kopf mit Status, Abschnitte
 * als Karten mit Beschreibungsspalte (Stammdaten, Mitgliedschaft, Bussentarif, Login & Rollen),
 * Fusszeile mit Verlauf und Löschen. Felder sammeln Änderungen in einem Entwurf; die schwebende
 * Leiste unten speichert oder verwirft sie gemeinsam. Login-Aktionen (einladen, Passwort, MFA,
 * entziehen) wirken sofort. */
export function PersonPage({
  initialPerson, templates, initialTemplateIds, roles: initialRoles, tariffs, initialInvite, initialMfa,
  permissions, actorPermissions, actorAssignedOnly = [], enabledFeatures, ownUserId, tenantRequiresMfa, assignmentsSection, payerSection,
}: Props) {
  const t = useTranslations("participants");
  const tManaged = useTranslations("common.hitobitoManaged");
  const tSuggestion = useTranslations("common.hitobitoManaged.suggestion");
  const locale = useLocale();
  const tUsers = useTranslations("users");
  const tNav = useTranslations("nav");
  const tSecurity = useTranslations("security");
  const tContact = useTranslations("contactDetails");
  const router = useRouter();
  const showToast = useToast();
  const confirm = useConfirm();
  const [person, setPerson] = useState(initialPerson);
  const [savedTemplateIds, setSavedTemplateIds] = useState(initialTemplateIds);
  const [draft, setDraft] = useState<Draft>(() => draftOf(initialPerson, initialTemplateIds));
  const [saving, setSaving] = useState(false);
  const [justSaved, setJustSaved] = useState(false);
  const [invite, setInvite] = useState(initialInvite);
  const [inviteAvailable, setInviteAvailable] = useState(false);
  // Versand eingerichtet, aber gestört (Backend notifications/delivery_status.py): nur ein Hinweis -
  // Einladungen bleiben möglich und gehen raus, sobald der Versand wieder funktioniert.
  const [mailDisturbed, setMailDisturbed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [passwordOpen, setPasswordOpen] = useState(false);
  const [password, setPassword] = useState("");
  const [mfaOpen, setMfaOpen] = useState(false);
  const [mfa, setMfa] = useState(initialMfa);
  const [exportOpen, setExportOpen] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);
  // Rollen lokal führen: im Seitenpanel bearbeitete Rollen gelten sofort in Kacheln, Rechten und Vorschau
  const [roles, setRoles] = useState(initialRoles);
  const [panelRole, setPanelRole] = useState<RoleRead | null>(null);
  // Übername beim Namen (1.17): aus der Person, nach Bearbeiten in der Kontaktkarte nachgeführt
  const [nickname, setNickname] = useState(initialPerson.nickname ?? null);
  const updateNickname = useCallback((value: string | null) => setNickname(value), []);
  // Kontaktkarte erst nach dem Laden der Seite nachladen (Bundle-Budget /participants/[id]); import()
  // statt next/dynamic (kein Neuaufteilen der Chunks, AUFTRAG 1.17)
  const [ContactSection, setContactSection] = useState<ContactSectionComponent | null>(null);
  useEffect(() => {
    if (!permissions.contactDetails) return;
    let cancelled = false;
    void import("@/components/participants/person-contact-section").then((loaded) => {
      if (!cancelled) setContactSection(() => loaded.PersonContactSection);
    });
    return () => { cancelled = true; };
  }, [permissions.contactDetails]);
  const [editing, setEditing] = useState<Record<CardKey, boolean>>({ person: false, membership: false, tariff: false });
  const [accessOpen, setAccessOpen] = useState(false);
  // «Verwalten ›»: Zugangsbereich erst beim Klick laden (import() statt next/dynamic, Bundle-Budget)
  const [AccessSection, setAccessSection] = useState<AccessSectionComponent | null>(null);
  const [activeTab, setActiveTab] = useState("overview");
  const editButtons = useRef<Partial<Record<CardKey, HTMLButtonElement | null>>>({});
  const formRefs = useRef<Partial<Record<CardKey, HTMLFormElement | null>>>({});
  const loginSectionRef = useRef<HTMLElement>(null);
  const loginTitleRef = useRef<HTMLHeadingElement>(null);

  const saved = useMemo(() => draftOf(person, savedTemplateIds), [person, savedTemplateIds]);
  const changes = changedKeys(draft, saved);
  const dirty = changes.length > 0;
  const isSelf = ownUserId === person.id;
  const loginStatus = person.login_status ?? (person.login_enabled ? "active" : "none");
  const required = tenantRequiresMfa || rolesNeedMfa(roles, saved.role_ids);
  // «Ansehen als …» nur für Konten ohne mehr Rechte als man selbst (Backend prüft genauso, 403)
  const previewAllowed = roles
    .filter((role) => saved.role_ids.includes(role.id))
    .every((role) => role.permissions.every((key) => actorPermissions.includes(key)));
  const mfaStatus = mfaState(Boolean(mfa?.has_factors), Boolean(mfa?.required) || required);

  useEffect(() => {
    if (!permissions.access) return;
    let cancelled = false;
    browserApiFetch<{ enabled: boolean; disturbed?: boolean }>("/api/auth/password-reset/available")
      .then((result) => {
        if (cancelled) return;
        setInviteAvailable(Boolean(result?.enabled));
        setMailDisturbed(Boolean(result?.disturbed));
      })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [permissions.access]);

  // Ungespeicherte Änderungen nicht stillschweigend verlieren (Tab schliessen, neu laden)
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  // «✓ Gespeichert» kurz zeigen, dann verschwindet die Leiste
  useEffect(() => {
    if (!justSaved) return;
    const timer = window.setTimeout(() => setJustSaved(false), SAVED_NOTICE_MS);
    return () => window.clearTimeout(timer);
  }, [justSaved]);

  const set = <K extends keyof Draft>(key: K, value: Draft[K]) => {
    setJustSaved(false);
    setDraft((current) => ({ ...current, [key]: value }));
  };
  const errorText = (error: unknown, fallback: string) => apiErrorMessage(error, tSecurity, "apiErrors", fallback);

  const cardDirty = (card: SaveKey) => GROUPS[card].some((key) => changes.includes(key));
  const rolesDirty = cardDirty("roles");
  const personBlocker: "displayName" | "loginEmail" | null = !draft.display_name.trim()
    ? "displayName"
    : person.login_enabled && !draft.email.trim() ? "loginEmail" : null;
  const membershipBlocker: "dates" | null = draft.joined_at && draft.left_at && draft.left_at < draft.joined_at ? "dates" : null;

  function startEdit(card: CardKey) {
    setEditing((current) => ({ ...current, [card]: true }));
    // Fokus ins Formular, sobald es gerendert ist
    window.requestAnimationFrame(() => formRefs.current[card]?.querySelector<HTMLElement>("input:not([disabled]), button:not([disabled])")?.focus());
  }

  function closeEdit(card: CardKey) {
    setEditing((current) => ({ ...current, [card]: false }));
    window.requestAnimationFrame(() => editButtons.current[card]?.focus());
  }

  function cancelEdit(card: SaveKey) {
    setDraft((current) => {
      const next = { ...current } as Record<string, unknown>;
      for (const key of GROUPS[card]) next[key] = saved[key];
      return next as Draft;
    });
    if (card !== "roles") closeEdit(card);
  }

  async function save(card: SaveKey) {
    const keys = GROUPS[card];
    if (!cardDirty(card) || saving) return;
    if ((card === "person" && personBlocker) || (card === "membership" && membershipBlocker)) return;
    setSaving(true);
    try {
      const fields: Record<string, unknown> = {};
      const plain = (["first_name", "last_name", "display_name", "email", "joined_at", "left_at"] as const).filter((key) => keys.includes(key));
      for (const key of plain) {
        if (draft[key] !== saved[key]) fields[key] = draft[key].trim() || (key === "display_name" ? draft[key] : null);
      }
      if (keys.includes("is_active") && draft.is_active !== saved.is_active) fields.is_active = draft.is_active;
      if (keys.includes("notify_without_login") && draft.notify_without_login !== saved.notify_without_login) fields.notify_without_login = draft.notify_without_login;
      if (card === "roles" && permissions.access) {
        if (!sameList(draft.role_ids, saved.role_ids)) fields.role_ids = draft.role_ids;
        // Ablaufdaten (1.18, Paket 7): nur für zugewiesene Rollen, als ISO am Tagesende bzw. null = unbefristet.
        if (!sameExpiry(draft.role_expirations, saved.role_expirations)) {
          fields.role_expirations = Object.fromEntries(
            draft.role_ids.map((id) => [id, expiryToIso(draft.role_expirations[id] ?? "")]),
          );
        }
      }
      if (Object.keys(fields).length) {
        await browserApiFetch<ParticipantSummary>(`/api/participants/${person.id}`, { method: "PATCH", body: JSON.stringify(fields) });
      }
      const loginEmailRequested = person.login_enabled && typeof fields.email === "string" ? fields.email : null;
      if (keys.includes("template_ids") && !sameList(draft.template_ids, saved.template_ids)) {
        await browserApiFetch(`/api/participants/${person.id}/templates`, { method: "PUT", body: JSON.stringify({ template_ids: draft.template_ids }) });
        setSavedTemplateIds(draft.template_ids);
      }
      if (keys.includes("tariff_id") && permissions.financeManage && draft.tariff_id !== saved.tariff_id) {
        await browserApiFetch(`/api/todo-fines/tariff-members/${person.id}`, {
          method: "PUT",
          body: JSON.stringify({ tariff_group_id: draft.tariff_id || null }),
        });
      }
      const updated = await browserApiFetch<ParticipantSummary>(`/api/participants/${person.id}`);
      setPerson(updated);
      // Nur die Felder dieser Karte aus dem Stand übernehmen, offene Eingaben anderer Karten bleiben
      const fresh = draftOf(updated, draft.template_ids) as Record<string, unknown>;
      setDraft((current) => {
        const next = { ...current } as Record<string, unknown>;
        for (const key of keys) next[key] = fresh[key];
        return next as Draft;
      });
      if (card === "roles") setJustSaved(true);
      else {
        closeEdit(card);
        showToast(t("person.savedToast"), "success");
      }
      // 1.10: neue Login-Adresse wartet auf die Bestätigung per Link (gleiche Meldung für jede Adresse)
      if (loginEmailRequested && updated.pending_email) showToast(t("person.emailPendingToast", { email: updated.pending_email }), "success");
    } catch (error) {
      showToast(errorText(error, t("toasts.saveFailed")), "error");
    } finally {
      setSaving(false);
    }
  }

  // Vorschlag für die Login-Adresse aus der Mitgliederdatenbank (1.12): Übernehmen = Bestätigungsweg
  // (access.manage, Schutzregel 1, Step-up), Ignorieren blendet nur den Hinweis aus
  async function emailSuggestion(action: "accept" | "ignore") {
    const address = person.external_email_suggestion ?? "";
    setBusy(true);
    try {
      await browserApiFetch(`/api/participants/${person.id}/hitobito-email/${action}`, { method: "POST" });
      await reload();
      showToast(action === "accept" ? tSuggestion("acceptedToast", { email: address }) : tSuggestion("ignoredToast"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", tSuggestion("failed")), "error");
    } finally {
      setBusy(false);
    }
  }

  async function reload() {
    const updated = await browserApiFetch<ParticipantSummary>(`/api/participants/${person.id}`);
    setPerson(updated);
    // Nur Login-Status/Rollen übernehmen, laufende Eingaben im Entwurf bleiben
    setDraft((current) => dirty ? current : {
      ...current,
      role_ids: (updated.roles ?? []).map((role) => role.id).sort(),
      role_expirations: Object.fromEntries(
        (updated.roles ?? []).filter((role) => role.expires_at).map((role) => [role.id, expiryDateOf(role.expires_at)]),
      ),
    });
    return updated;
  }

  async function sendInvite() {
    setBusy(true);
    try {
      const created = await browserApiFetch<ParticipantInvite>(`/api/participants/${person.id}/invite`, { method: "POST" });
      setInvite(created);
      await reload();
      showToast(t("invite.sentToast", { email: person.email ?? "" }), "success");
    } catch (error) {
      showToast(errorText(error, t("invite.failed")), "error");
    } finally {
      setBusy(false);
    }
  }

  async function revokeInvite() {
    const ok = await confirm({ message: t("invite.revokeConfirm", { name: person.display_name }), tone: "danger", confirmLabel: t("invite.revoke") });
    if (!ok) return;
    setBusy(true);
    try {
      await browserApiFetch(`/api/participants/${person.id}/invite`, { method: "DELETE" });
      setInvite(null);
      await reload();
      showToast(t("invite.revokedToast"), "success");
    } catch (error) {
      showToast(errorText(error, t("invite.failed")), "error");
    } finally {
      setBusy(false);
    }
  }

  async function setLoginPassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (password.length < 12) return;
    setBusy(true);
    try {
      await browserApiFetch(`/api/participants/${person.id}`, {
        method: "PATCH",
        body: JSON.stringify({ login_enabled: true, password }),
      });
      setPasswordOpen(false);
      setPassword("");
      const updated = await reload();
      // 1.10: mit Mailversand wird der Login erst mit der Bestätigung der Adresse aktiv
      showToast(updated.login_enabled ? tUsers("toasts.loginEnabled") : t("person.loginConfirmSentToast", { email: person.email ?? "" }), "success");
    } catch (error) {
      showToast(errorText(error, tUsers("toasts.loginEnableFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  async function unlinkHitobito() {
    const source = hitobitoSourceName(tManaged, person.external_source, person.external_source_name);
    const ok = await confirm({
      title: tManaged("unlinkTitle", { source }),
      message: tManaged("unlinkMessage", { source, name: person.display_name }),
      confirmLabel: tManaged("unlinkConfirm"),
    });
    if (!ok) return;
    setBusy(true);
    try {
      await browserApiFetch(`/api/integrations/hitobito/people/${person.id}/unlink`, { method: "POST" });
      const updated = await browserApiFetch<ParticipantSummary>(`/api/participants/${person.id}`);
      setPerson(updated);
      setDraft(draftOf(updated, draft.template_ids));
      showToast(tManaged("unlinkedToast", { source }), "success");
    } catch (error) {
      showToast(errorText(error, t("toasts.saveFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  async function cancelEmailChange() {
    setBusy(true);
    try {
      await browserApiFetch(`/api/participants/${person.id}/email-change`, { method: "DELETE" });
      await reload();
      showToast(t("person.emailPendingCancelled"), "success");
    } catch (error) {
      showToast(errorText(error, t("toasts.saveFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  async function revokeLogin() {
    const ok = await confirm({
      title: tUsers("revokeLogin.confirmTitle", { name: person.display_name }),
      message: tUsers("revokeLogin.confirmMessage", { name: person.display_name }),
      tone: "danger",
      confirmLabel: tUsers("revokeLogin.action"),
    });
    if (!ok) return;
    setBusy(true);
    try {
      await browserApiFetch(`/api/participants/${person.id}`, { method: "PATCH", body: JSON.stringify({ login_enabled: false }) });
      await reload();
      showToast(tUsers("revokeLogin.done", { name: person.display_name }), "success");
    } catch (error) {
      showToast(errorText(error, tUsers("revokeLogin.failed")), "error");
    } finally {
      setBusy(false);
    }
  }

  async function deletePerson() {
    const ok = await confirm({
      title: t("deleteDialog.title", { name: person.display_name }),
      message: person.login_enabled ? t("deleteDialog.messageWithLogin") : t("deleteDialog.message"),
      tone: "danger",
      confirmLabel: t("deleteDialog.confirm"),
    });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/participants/${person.id}`, { method: "DELETE" });
      showToast(t("toasts.deletedSingle", { name: person.display_name }), "success");
      router.push("/participants");
    } catch (error) {
      showToast(errorText(error, t("toasts.deleteFailed")), "error");
    }
  }

  async function closeMfa() {
    setMfaOpen(false);
    try {
      setMfa(await browserApiFetch<UserMfaOverview>(`/api/users/${person.id}/mfa`));
    } catch {
      // Status bleibt wie zuletzt geladen
    }
  }

  async function openAccess() {
    const loaded = await import("@/components/participants/person-access-section");
    setAccessSection(() => loaded.PersonAccessSection);
    setAccessOpen(true);
    window.requestAnimationFrame(() => {
      loginSectionRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
      loginTitleRef.current?.focus({ preventScroll: true });
    });
  }

  async function copyEmail() {
    try {
      await navigator.clipboard.writeText(person.email ?? "");
      showToast(t("person.emailCopied"), "success");
    } catch {
      // Zwischenablage nicht verfügbar: nichts zu tun, die Adresse steht daneben
    }
  }

  const defaultTariff = tariffs.find((tariff) => tariff.is_default);
  const tariffLabel = (id: string) =>
    id ? tariffs.find((tariff) => tariff.id === id)?.name ?? "–" : t("person.tariffStandard", { name: defaultTariff?.name ?? "–" });
  // Der Standardtarif steht im Entwurf als "" (keine eigene Zuordnung)
  const tariffValue = (tariff: FineTariffGroup) => (tariff.is_default ? "" : tariff.id);
  const tariffSelected = (tariff: FineTariffGroup) =>
    draft.tariff_id === tariff.id || (tariff.is_default && draft.tariff_id === "");
  const today = todayIso();
  const hasLeft = Boolean(person.left_at && person.left_at < today);
  const emailChanged = draft.email.trim() !== (person.email ?? "");
  const canInvite = inviteAvailable && Boolean(person.email) && person.is_active && !hasLeft && !emailChanged;
  // Mit aktivem Login ist die E-Mail zugleich die Login-Adresse (Backend verlangt sie dann)
  const hasLoginAddress = Boolean(person.login_enabled);
  // Login-Adresse, Aktiv und Austritt eines Kontos mit Login ändert nur access.manage (Backend 403):
  // ohne Recht schreibgeschützt mit Hinweis statt eines Fehlers beim Speichern (A-8)
  const loginFieldsLocked = hasLoginAddress && !permissions.access;
  // Mitteilungen ohne Login einschalten nur mit «Benutzer & Rollen verwalten» (Entscheid E10); ausschalten darf jeder hier
  const notifyNeedsAccess = !permissions.access && !saved.notify_without_login;
  const composedName = [draft.first_name.trim(), draft.last_name.trim()].filter(Boolean).join(" ");
  // Datenhoheit hitobito (1.12): übernommene Felder nur lesend, Änderung in hitobito
  const managed = hitobitoManaged(person);
  const locked = (field: Parameters<typeof isHitobitoManaged>[1]) => isHitobitoManaged(person, field);
  // Gesperrte Felder (1.13.1) als LockedField statt readOnly-Input: nicht anklickbar/fokussierbar,
  // der Sperrgrund (hitobito-Hinweis bzw. fehlendes Recht) ist die Beschreibung für Screenreader
  const MANAGED_REASON = "person-hitobito-managed";
  const LOGIN_EMAIL_REASON = "person-email-no-permission";
  const LOGIN_STATUS_REASON = "person-login-no-permission";
  const emailLocked = locked("email") || loginFieldsLocked;
  const leftAtLocked = locked("left_at") || loginFieldsLocked;
  const selectedTemplates = draft.template_ids.filter((id) => templates.some((template) => template.id === id)).length;

  const status = person.left_at
    ? { variant: "warning" as const, label: t("person.status.left", { date: formatDate(person.left_at) }) }
    : person.is_active
      ? { variant: "success" as const, label: t("person.status.active") }
      : { variant: "neutral" as const, label: t("person.status.inactive") };

  const menuItems: ActionMenuItem[] = [];
  if (permissions.dataExport && !isSelf) {
    menuItems.push({ label: t("personalData.action"), onClick: () => setExportOpen(true) });
  }
  if (loginStatus === "active" && permissions.access && !isSelf) {
    menuItems.push({ label: tUsers("revokeLogin.action"), onClick: () => void revokeLogin(), danger: true });
  }

  const tariffOptions = defaultTariff
    ? [defaultTariff, ...tariffs.filter((tariff) => !tariff.is_default)]
    : tariffs;

  const cardActions = (card: CardKey, allowed: boolean) => (
    allowed && !editing[card] ? (
      <button ref={(node) => { editButtons.current[card] = node; }} type="button" className="button-secondary button-ghost" onClick={() => startEdit(card)}>
        {t("person.edit")}
      </button>
    ) : null
  );
  const formActions = (card: CardKey, blockerKey: "displayName" | "loginEmail" | "dates" | null) => (
    <>
      {blockerKey ? <p className="pp-form-error" role="status">{t(`person.blockers.${blockerKey}`)}</p> : null}
      <div className="pp-form-actions">
        <button type="button" className="button-ghost" disabled={saving} onClick={() => cancelEdit(card)}>{t("person.cancel")}</button>
        <button type="submit" className="button-primary" disabled={saving || blockerKey !== null || !cardDirty(card)}>{t("editModal.save")}</button>
      </div>
    </>
  );

  const roleList = permissions.access ? roles.filter((role) => saved.role_ids.includes(role.id)) : (person.roles ?? []);
  const roleBadges = roleList.map((role) => roleName(role, tNav)).sort((a, b) => a.localeCompare(b));
  const loginVariant = loginStatus === "active" ? "success" as const : loginStatus === "invited" ? "info" as const : "neutral" as const;
  const sinceMonth = person.joined_at ? `${person.joined_at.slice(5, 7)}.${person.joined_at.slice(0, 4)}` : "";
  const heroStatus = person.left_at || !person.is_active || !sinceMonth ? status : { ...status, label: t("person.activeSince", { date: sinceMonth }) };
  const fullName = [person.first_name, person.last_name].filter(Boolean).join(" ");
  const tabs = [
    { key: "overview", href: "#person-top" },
    permissions.contactDetails ? { key: "contact", href: "#person-contact" } : null,
    assignmentsSection ? { key: "assignments", href: "#person-assignments" } : null,
    { key: "membership", href: "#person-membership" },
    { key: "login", href: "#person-login-summary" },
    permissions.financeRead ? { key: "tariff", href: "#person-tariff" } : null,
  ].filter((tab): tab is { key: string; href: string } => tab !== null);
  const emailStatus = (
    <>
      {hasLoginAddress && !person.pending_email && permissions.access ? (
        <HitobitoEmailSuggestion person={person} source={hitobitoSourceName(tManaged, person.external_source, person.external_source_name)} busy={busy}
          onAccept={() => void emailSuggestion("accept")} onIgnore={() => void emailSuggestion("ignore")} />
      ) : null}
      {hasLoginAddress && person.pending_email ? (
        <div className="field-stack" role="status">
          <span className="person-email-change">
            {person.external_pending_email
              ? person.pending_email_expires_at
                ? tManaged("pending", { source: hitobitoSourceName(tManaged, person.external_source, person.external_source_name), email: person.pending_email, expires: formatDateTime(person.pending_email_expires_at, locale) })
                : tManaged("pendingQueued", { source: hitobitoSourceName(tManaged, person.external_source, person.external_source_name), email: person.pending_email })
              : person.pending_email_expires_at
                ? t("person.emailPending", { email: person.pending_email, expires: formatDateTime(person.pending_email_expires_at, locale) })
                : t("person.emailPendingQueued", { email: person.pending_email })}
          </span>
          {permissions.access ? (
            <div className="table-actions table-actions-start">
              <button type="button" className="button-ghost" disabled={busy} onClick={() => void cancelEmailChange()}>{t("person.emailPendingCancel")}</button>
            </div>
          ) : null}
        </div>
      ) : null}
    </>
  );

  return (
    <div className="grid person-page" id="person-top">
      <Link href="/participants" className="person-back-link">{t("person.back")}</Link>

      <header className="pp-hero">
        <span className={`participant-avatar pp-hero-avatar participant-avatar-tone-${avatarTone(person.id)}`} aria-hidden="true">
          {participantInitials(person)}
        </span>
        <div className="pp-hero-text">
          <div className="pp-hero-name">
            <h1 className="pp-hero-title">{person.display_name}</h1>
            {nickname ? <span className="pp-hero-nickname" data-testid="person-nickname">{tContact("nicknameQuoted", { nickname })}</span> : null}
          </div>
          {person.email ? (
            <p className="pp-hero-mail">
              <span>{person.email}</span>
              <button type="button" className="button-icon-soft-sm" aria-label={t("person.copyEmail")} title={t("person.copyEmail")} onClick={() => void copyEmail()}>
                <PersonIcon name="copy" size={14} />
              </button>
            </p>
          ) : null}
          <div className="pp-chips">
            <Badge variant={heroStatus.variant} dot>{heroStatus.label}</Badge>
            {person.external_source ? <Badge variant="info">{t(`externalSource.${person.external_source}`, { source: hitobitoSourceName(tManaged, person.external_source, person.external_source_name) })}</Badge> : null}
            <Badge variant={loginVariant}>{t(`person.loginStatus.${loginStatus}`)}</Badge>
            {roleBadges.length ? <Badge variant="neutral">{roleBadges.join(", ")}</Badge> : null}
          </div>
        </div>
        <div className="pp-hero-actions">
          {permissions.access && previewAllowed && loginStatus !== "none" ? (
            <button type="button" className="button-secondary" onClick={() => setPreviewOpen(true)}>
              {t("person.previewAction")}
            </button>
          ) : null}
          {menuItems.length ? <ActionMenu items={menuItems} ariaLabel={t("person.moreActions")} /> : null}
        </div>
      </header>

      <nav className="pp-tabs" aria-label={t("person.tabsLabel")}>
        {tabs.map((tab) => (
          <a key={tab.key} href={tab.href} className="pp-tab" aria-current={activeTab === tab.key ? "true" : undefined} onClick={() => setActiveTab(tab.key)}>
            {t(`person.tabs.${tab.key}`)}
          </a>
        ))}
      </nav>

      <div className="pp-grid">
        <div className="pp-col">
          <PersonCard id="person-master" icon={<PersonIcon name="person" />} title={t("person.sections.master")} editing={editing.person} actions={cardActions("person", true)}>
            {managed ? (
              <HitobitoManagedNotice
                person={person}
                id="person-hitobito-managed"
                busy={busy}
                onUnlink={permissions.integrations ? () => void unlinkHitobito() : undefined}
              />
            ) : null}
            {editing.person ? (
              <form ref={(node) => { formRefs.current.person = node; }} className="pp-form" onSubmit={(event) => { event.preventDefault(); void save("person"); }}>
                <div className="two-col">
                  {locked("first_name") ? (
                    <LockedField label={t("editModal.firstName")} value={draft.first_name} reasonId={MANAGED_REASON} testId="person-first-name-locked" />
                  ) : (
                    <label className="field-stack">
                      <span className="field-label">{t("editModal.firstName")}</span>
                      <input value={draft.first_name} onChange={(event) => set("first_name", event.target.value)} />
                    </label>
                  )}
                  {locked("last_name") ? (
                    <LockedField label={t("editModal.lastName")} value={draft.last_name} reasonId={MANAGED_REASON} />
                  ) : (
                    <label className="field-stack">
                      <span className="field-label">{t("editModal.lastName")}</span>
                      <input value={draft.last_name} onChange={(event) => set("last_name", event.target.value)} />
                    </label>
                  )}
                </div>
                {locked("display_name") ? (
                  <LockedField label={t("editModal.displayName")} value={draft.display_name} reasonId={MANAGED_REASON} />
                ) : (
                  <div className="field-stack">
                    <div className="person-field-head">
                      <label htmlFor="person-display-name" className="field-label">{t("editModal.displayName")}</label>
                      <button type="button" className="person-inline-action" disabled={!composedName || composedName === draft.display_name}
                        onClick={() => set("display_name", composedName)}>
                        {t("person.displayNameFromParts")}
                      </button>
                    </div>
                    <input id="person-display-name" required value={draft.display_name}
                      onChange={(event) => set("display_name", event.target.value)} />
                  </div>
                )}
                <div className="field-stack">
                  {emailLocked ? (
                    <LockedField label={t("editModal.email")} value={draft.email} reasonId={locked("email") ? MANAGED_REASON : LOGIN_EMAIL_REASON}
                      labelAside={hasLoginAddress ? <Badge variant="info">{t("person.loginBadge")}</Badge> : null} testId="person-email-locked" />
                  ) : (
                    <>
                      <div className="person-field-head">
                        <label htmlFor="person-email" className="field-label">{t("editModal.email")}</label>
                        {hasLoginAddress ? <Badge variant="info">{t("person.loginBadge")}</Badge> : null}
                      </div>
                      <input id="person-email" type="email" value={draft.email} onChange={(event) => set("email", event.target.value)} />
                    </>
                  )}
                  {locked("email") ? null : loginFieldsLocked ? (
                    <span className="field-help" id={LOGIN_EMAIL_REASON} data-testid="person-email-no-permission">{t("person.emailLoginNoPermission")}</span>
                  ) : hasLoginAddress && emailChanged ? (
                    <span className="person-email-change" role="status">
                      {draft.email.trim()
                        ? t(inviteAvailable ? "person.emailLoginChangedConfirm" : "person.emailLoginChanged", { email: person.email ?? "" })
                        : t("person.blockers.loginEmail")}
                    </span>
                  ) : (
                    <span className="field-help">{hasLoginAddress ? t(inviteAvailable ? "person.emailLoginHelpConfirm" : "person.emailLoginHelp") : t("person.emailHelp")}</span>
                  )}
                </div>
                {loginStatus !== "active" ? (
                  <label className="checkbox-line person-checkbox-line">
                    <input type="checkbox" checked={draft.notify_without_login} disabled={!draft.email.trim() || notifyNeedsAccess}
                      onChange={(event) => set("notify_without_login", event.target.checked)} />
                    <span className="person-check-text">
                      <span>{t("editModal.notifyWithoutLogin")}</span>
                      <span className="field-help">
                        {notifyNeedsAccess ? t("editModal.notifyWithoutLoginNeedsAccess") : draft.email.trim() ? t("editModal.notifyWithoutLoginHint") : t("editModal.notifyWithoutLoginNeedsEmail")}
                      </span>
                    </span>
                  </label>
                ) : null}
                {formActions("person", personBlocker)}
              </form>
            ) : (
              <dl className="pp-dl">
                <div><dt>{t("person.fullName")}</dt><dd>{fullName || "–"}</dd></div>
                <div>
                  <dt>{t("editModal.displayName")}</dt>
                  <dd>{person.display_name} <small className="pp-note">{t("person.descriptions.master")}</small></dd>
                </div>
                <div>
                  <dt>{t("editModal.email")}</dt>
                  <dd>{person.email || "–"}{hasLoginAddress ? <Badge variant="info">{t("person.loginBadge")}</Badge> : null}</dd>
                </div>
                {loginStatus !== "active" ? (
                  <div><dt>{t("person.notifyRow")}</dt><dd>{person.notify_without_login ? t("person.yes") : t("person.no")}</dd></div>
                ) : null}
              </dl>
            )}
            {emailStatus}
          </PersonCard>

          {permissions.contactDetails && ContactSection ? (
            <ContactSection personId={person.id} displayName={person.display_name} canEdit={Boolean(permissions.contactEdit)} onNicknameChange={updateNickname} ownership={person} />
          ) : null}

          {assignmentsSection}
        </div>

        <div className="pp-col">
          {payerSection}
          <PersonCard id="person-membership" icon={<PersonIcon name="calendar" />} title={t("person.sections.membership")} editing={editing.membership} actions={cardActions("membership", true)}>
            {editing.membership ? (
              <form ref={(node) => { formRefs.current.membership = node; }} className="pp-form" onSubmit={(event) => { event.preventDefault(); void save("membership"); }}>
                <label className="profile-toggle">
                  <span className="profile-toggle-text">
                    <span>{t("person.activeMember")}</span>
                    <span className="field-help">{t(draft.is_active ? "person.activeMemberOn" : "person.activeMemberOff")}</span>
                    {loginFieldsLocked ? <span className="field-help" id={LOGIN_STATUS_REASON}>{t("person.loginStatusNoPermission")}</span> : null}
                  </span>
                  <input type="checkbox" role="switch" checked={draft.is_active} disabled={loginFieldsLocked} onChange={(event) => set("is_active", event.target.checked)} />
                  <span className="album-picker-switch-track" aria-hidden="true" />
                </label>
                <div className="two-col">
                  {locked("joined_at") ? (
                    <LockedField label={t("editModal.joinedAt")} value={formatDate(draft.joined_at)} reasonId={MANAGED_REASON} />
                  ) : (
                    <label className="field-stack">
                      <span className="field-label">{t("editModal.joinedAt")}</span>
                      <DateInput value={draft.joined_at} onChange={(value) => set("joined_at", value)} />
                    </label>
                  )}
                  {leftAtLocked ? (
                    <LockedField label={t("editModal.leftAt")} value={formatDate(draft.left_at)} reasonId={locked("left_at") ? MANAGED_REASON : LOGIN_STATUS_REASON} />
                  ) : (
                    <label className="field-stack">
                      <span className="field-label">{t("editModal.leftAt")}</span>
                      <DateInput value={draft.left_at} min={draft.joined_at || undefined} onChange={(value) => set("left_at", value)} />
                    </label>
                  )}
                </div>
                <span className="field-help">{locked("joined_at") ? tManaged("membershipHelp", { source: hitobitoSourceName(tManaged, person.external_source, person.external_source_name) }) : t("person.membershipHelp")}</span>
                <div className="field-stack" role="group" aria-labelledby="person-templates-label">
                  <div className="person-field-head">
                    <span id="person-templates-label" className="field-label">{t("person.attendanceLists")}</span>
                    {templates.length ? (
                      <span className="person-counter num">{t("person.attendanceCount", { selected: selectedTemplates, total: templates.length })}</span>
                    ) : null}
                  </div>
                  {templates.length ? (
                    <div className="person-checklist">
                      {templates.map((template) => {
                        const checked = draft.template_ids.includes(template.id);
                        return (
                          <label key={template.id} className={`person-check-row${checked ? " person-check-row-active" : ""}`}>
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={(event) => set("template_ids", (event.target.checked
                                ? [...new Set([...draft.template_ids, template.id])]
                                : draft.template_ids.filter((id) => id !== template.id)).sort())}
                            />
                            <span className="person-check-text">
                              <strong>{template.name}</strong>
                              {template.description ? <span className="muted">{template.description}</span> : null}
                            </span>
                          </label>
                        );
                      })}
                    </div>
                  ) : (
                    <span className="muted">{permissions.templates === false ? t("person.templatesNoPermission") : t("person.noTemplates")}</span>
                  )}
                </div>
                {formActions("membership", membershipBlocker)}
              </form>
            ) : (
              <dl className="pp-dl">
                <div><dt>{t("person.activeMember")}</dt><dd>{person.is_active ? t("person.yes") : t("person.no")}</dd></div>
                <div><dt>{t("editModal.joinedAt")}</dt><dd className="num">{person.joined_at ? formatDate(person.joined_at) : "–"}</dd></div>
                <div><dt>{t("editModal.leftAt")}</dt><dd className="num">{person.left_at ? formatDate(person.left_at) : "–"}</dd></div>
                <div>
                  <dt>{t("person.attendanceLists")}</dt>
                  <dd>
                    {templates.length ? (
                      <>
                        <span className="pp-roles">
                          {templates.filter((template) => savedTemplateIds.includes(template.id)).map((template) => <Badge key={template.id} variant="neutral">{template.name}</Badge>)}
                        </span>
                        <small className="pp-note num">{t("person.attendanceCount", { selected: savedTemplateIds.filter((id) => templates.some((template) => template.id === id)).length, total: templates.length })}</small>
                      </>
                    ) : <span className="muted">{permissions.templates === false ? t("person.templatesNoPermission") : t("person.noTemplates")}</span>}
                  </dd>
                </div>
              </dl>
            )}
          </PersonCard>

          <PersonCard
            id="person-login-summary"
            icon={<PersonIcon name="key" />}
            title={t("person.sections.login")}
            actions={permissions.access ? (
              <button type="button" className="button-secondary button-ghost" aria-expanded={accessOpen} aria-controls="person-login" onClick={() => (accessOpen ? setAccessOpen(false) : void openAccess())}>
                {t("person.manage")}
              </button>
            ) : null}
          >
            <dl className="pp-dl">
              <div>
                <dt>{t("person.loginLabel")}</dt>
                <dd>
                  <span className={loginStatus === "active" ? "pp-status-ok" : undefined}>{t(`person.loginStatus.${loginStatus}`)}</span>
                  {loginStatus === "active" && permissions.access && person.last_login_at ? (
                    <small className="pp-note">{t("person.access.rowLastLogin")}: {formatDateTime(person.last_login_at, locale)}</small>
                  ) : null}
                </dd>
              </div>
              {permissions.access && mfa ? (
                <div><dt>{t("person.access.rowMfa")}</dt><dd>{tUsers(`access.mfa.${mfaStatus}`)}</dd></div>
              ) : null}
              <div>
                <dt>{t("person.roles")}</dt>
                <dd>
                  {roleBadges.length ? (
                    <span className="pp-roles">{roleBadges.map((name) => <Badge key={name} variant="info">{name}</Badge>)}</span>
                  ) : <span className="muted">{t("person.rolesNone")}</span>}
                </dd>
              </div>
            </dl>
          </PersonCard>

          {permissions.financeRead ? (
            <PersonCard id="person-tariff" icon={<PersonIcon name="fines" />} title={t("person.sections.tariff")} editing={editing.tariff}
              actions={cardActions("tariff", permissions.financeManage && tariffs.length > 1)}>
              {editing.tariff ? (
                <form ref={(node) => { formRefs.current.tariff = node; }} className="pp-form" onSubmit={(event) => { event.preventDefault(); void save("tariff"); }}>
                  <p className="pp-note">{t("person.descriptions.tariff")}</p>
                  <div
                    className={tariffs.length >= TARIFF_LIST_FROM ? "person-checklist" : "person-tariff-cards"}
                    role="radiogroup"
                    aria-labelledby="person-tariff-title"
                  >
                    {tariffOptions.map((tariff) => {
                      const selected = tariffSelected(tariff);
                      const list = tariffs.length >= TARIFF_LIST_FROM;
                      const base = list ? "person-check-row" : "person-tariff-card";
                      return (
                        <label key={tariff.id} className={`${base}${selected ? ` ${base}-active` : ""}`}>
                          <input type="radio" name="person-tariff" checked={selected} onChange={() => set("tariff_id", tariffValue(tariff))} />
                          <span className="person-check-text">
                            <strong>{tariff.name}</strong>
                            <span className="muted">
                              {tariff.is_default ? t("person.tariffDefaultHint") : t("person.tariffMembers", { count: tariff.member_count })}
                            </span>
                          </span>
                        </label>
                      );
                    })}
                  </div>
                  {formActions("tariff", null)}
                </form>
              ) : tariffs.length === 0 ? (
                <p className="muted">{t("person.noTariffs")}</p>
              ) : (
                <>
                  <dl className="pp-dl">
                    <div><dt>{t("person.tariff")}</dt><dd>{tariffLabel(saved.tariff_id)}</dd></div>
                  </dl>
                  <p className="pp-note">
                    {!permissions.financeManage ? t("person.tariffReadOnly", { tariff: tariffLabel(saved.tariff_id) }) : tariffs.length === 1 ? t("person.tariffSingle") : t("person.descriptions.tariff")}
                  </p>
                  {permissions.financeManage ? <Link href="/fine-settings" className="person-section-link">{t("person.manageTariffs")}</Link> : null}
                </>
              )}
            </PersonCard>
          ) : null}
        </div>
      </div>

      {accessOpen && AccessSection ? (
        <AccessSection
          sectionRef={loginSectionRef}
          titleRef={loginTitleRef}
          person={person}
          loginStatus={loginStatus}
          hasLeft={hasLeft}
          isSelf={isSelf}
          canManage={permissions.access}
          busy={busy}
          invite={invite}
          canInvite={canInvite}
          canSetPassword={Boolean(person.email) && !emailChanged && person.is_active && !hasLeft}
          inviteAvailable={inviteAvailable}
          mailDisturbed={mailDisturbed}
          emailChanged={emailChanged}
          mfa={mfa}
          mfaStatus={mfaStatus}
          roles={roles}
          draftRoleIds={draft.role_ids}
          savedRoleIds={saved.role_ids}
          onRoleIdsChange={(ids) => set("role_ids", [...ids].sort())}
          draftExpirations={draft.role_expirations}
          onExpirationChange={(roleId, date) => setDraft((current) => ({ ...current, role_expirations: { ...current.role_expirations, [roleId]: date } }))}
          actorPermissions={actorPermissions}
          enabledFeatures={enabledFeatures}
          previewAllowed={previewAllowed}
          previewOpen={() => setPreviewOpen(true)}
          onEditRole={setPanelRole}
          onInvite={() => void sendInvite()}
          onRevokeInvite={() => void revokeInvite()}
          onSetPassword={() => { setPassword(""); setPasswordOpen(true); }}
          onOpenMfa={() => setMfaOpen(true)}
          onRevokeLogin={() => void revokeLogin()}
        />
      ) : null}

      <footer className="pp-page-foot">
        <span className="pp-page-foot-meta">
          {person.created_at ? <span>{t("person.createdAt", { date: formatDate(person.created_at) })}</span> : null}
          {person.updated_at ? <span>{t("person.updatedAt", { date: formatDate(person.updated_at) })}</span> : null}
        </span>
        {!isSelf ? (
          <button type="button" className="button-ghost pp-delete" onClick={() => void deletePerson()}>{t("person.deleteMember")}</button>
        ) : null}
      </footer>

      {rolesDirty || justSaved ? (
        <div className={`person-save-bar${rolesDirty ? "" : " person-save-bar-done"}`} role="region" aria-label={rolesDirty ? t("person.unsaved") : t("person.saved")}>
          {rolesDirty ? (
            <>
              <span className="person-save-bar-text">{t("person.unsavedCount", { count: 1 })}</span>
              <button type="button" className="button-ghost" disabled={saving} onClick={() => cancelEdit("roles")}>{t("person.discard")}</button>
              <button type="button" className="button-primary" disabled={saving} onClick={() => void save("roles")}>{t("editModal.save")}</button>
            </>
          ) : (
            <span className="person-save-bar-text" role="status">{t("person.savedCheck")}</span>
          )}
        </div>
      ) : null}

      <Modal open={passwordOpen} onClose={() => setPasswordOpen(false)} title={tUsers("enableLoginForTitle", { name: person.display_name })} description={t(inviteAvailable ? "person.passwordDescriptionConfirm" : "person.passwordDescription")}>
        <ModalSaveForm className="grid" onSubmit={setLoginPassword}>
          <label className="field-stack">
            <span className="field-label">{tUsers("password")}</span>
            <input type="password" autoComplete="new-password" value={password} minLength={12} onChange={(event) => setPassword(event.target.value)} />
            <span className="field-help">{tUsers("passwordHelpSet")}</span>
          </label>
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={() => setPasswordOpen(false)}>{tUsers("cancel")}</button>
            <button data-modal-save type="submit" className="button-primary" disabled={busy || password.length < 12}>{tUsers("enableLogin")}</button>
          </div>
        </ModalSaveForm>
      </Modal>

      <MfaAdminModal
        open={mfaOpen}
        onClose={() => void closeMfa()}
        title={tUsers("mfaTitle", { name: person.display_name })}
        loadPath={mfaOpen ? `/api/users/${person.id}/mfa` : null}
        deletePathBase={mfaOpen ? `/api/users/${person.id}/mfa/factors` : null}
      />

      {panelRole ? (
        <RoleSidePanel
          role={panelRole}
          accountName={person.display_name}
          unsavedChanges={dirty}
          actorPermissions={actorPermissions}
          actorAssignedOnly={actorAssignedOnly}
          enabledFeatures={enabledFeatures}
          canCustomize={enabledFeatures.includes("custom_roles")}
          onClose={() => setPanelRole(null)}
          onSaved={(saved) => {
            setRoles((current) => current.map((role) => (role.id === saved.id ? saved : role)));
            setPanelRole(null);
          }}
        />
      ) : null}

      {previewOpen ? (
        <AccessPreviewModal open onClose={() => setPreviewOpen(false)} userId={person.id} name={person.display_name} canViewHistory={actorPermissions.includes("activity.read")} />
      ) : null}

      {exportOpen ? (
        <ProtectedExportModal
          open
          title={t("personalData.title", { name: person.display_name })}
          description={t("personalData.description")}
          path={`/api/participants/${person.id}/personal-data`}
          fallbackFilename="hocx-data.zip"
          onClose={() => setExportOpen(false)}
        />
      ) : null}
    </div>
  );
}
