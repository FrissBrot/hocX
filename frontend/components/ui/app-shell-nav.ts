import { SessionInfo } from "@/types/api";
import { can, featureAccess, rolesLabel } from "@/lib/permissions";
import { finesEnabled } from "@/lib/fines-access";
import { NavIconKey } from "@/components/ui/nav-icons";
import { isEventView } from "@/components/projects/access";

// labelKey/titleKey sind next-intl-Schluessel im "nav"-Namespace (frontend/messages/<locale>/nav.json),
// keine fertigen Texte - uebersetzt wird erst beim Rendern (app-shell.tsx), weil buildNav selbst
// keine React-Komponente ist und daher keinen useTranslations()-Hook aufrufen kann.
//
// match:   weitere Routen, die den Eintrag aktiv halten (Geschwister-Tabs, siehe RouteTabs)
// exact:   nur genau diese Route (z. B. /tenant-settings, dessen Unterseiten eigene Einträge sind)
// exclude: Unterrouten, die zu einem anderen Eintrag gehören (z. B. /documents/brand)
// crumbs: Unterseiten mit eigener Beschriftung in der Kopfzeile («Kasse / Jahre» statt «Kasse / Konten»);
// Schlüssel = Pfad-Präfix, Wert = labelKey im "nav"-Namespace. Die Seitenleiste markiert weiter `href`.
export type NavLink = {
  href: string; labelKey: string; icon: NavIconKey; match?: string[]; exact?: boolean; exclude?: string[]; crumbs?: Record<string, string>;
};

/** Beschriftung der Kopfzeile für einen aktiven Link: Unterseite aus `crumbs`, sonst der Link. */
export function navCrumbLabelKey(link: NavLink, pathname: string): string {
  for (const [prefix, labelKey] of Object.entries(link.crumbs ?? {})) {
    if (matchesPrefix(prefix, pathname)) return labelKey;
  }
  return link.labelKey;
}
// `titleKey: null` renders the links flat, without a group heading (Übersicht, Meine Aufgaben).
export type NavGroup = { titleKey: string | null; links: NavLink[] };

// Einstellung, die zu einem Arbeitsbereich gehört (z. B. Bussen-Regeln zur Kasse): Auf den Seiten
// `hrefs` zeigt die Kopfzeile ein Zahnrad zur Einstellung, auf der Einstellung den Chip «← Zurück
// zu <titleKey>» (relatedNavLink). titleKey ist ein Schlüssel im "nav"-Namespace.
export type SettingsArea = { titleKey: string; hrefs: string[] };
// badge: Zahl, die die Darstellung zur Laufzeit holt (setupOpen = offene Einrichtungsschritte,
// GET /api/setup/summary in settings-frame.tsx); buildSettingsNav bleibt ohne Datenabfrage.
export type SettingsLink = NavLink & { area?: SettingsArea; badge?: "setupOpen" };
export type SettingsGroup = { titleKey: string; links: SettingsLink[] };

/** Beschriftung des Einstellungen-Knopfs und der Kopfzeile (nav.groups.settings). */
export const SETTINGS_GROUP = "groups.settings";

/** Übersicht aller Einstellungen (Knopf unten in der Seitenleiste, Design «hocX Einstellungen»). */
export const SETTINGS_HREF = "/settings";

/** Rollen des angemeldeten Kontos für Kopfzeile/Profil (mehrere möglich), sonst "Status". */
export function formatRoleLabel(session: Pick<SessionInfo, "roles"> | null | undefined, t: (key: string) => string): string {
  return rolesLabel(session?.roles, t) || t("roles.status");
}

function matchesPrefix(prefix: string, pathname: string): boolean {
  return pathname === prefix || pathname.startsWith(`${prefix}/`);
}

export function isNavLinkActive(link: NavLink, pathname: string): boolean {
  if (link.exclude?.some((prefix) => matchesPrefix(prefix, pathname))) {
    return false;
  }
  if (link.exact) {
    return pathname === link.href || (link.match ?? []).some((prefix) => matchesPrefix(prefix, pathname));
  }
  return [link.href, ...(link.match ?? [])].some((prefix) => matchesPrefix(prefix, pathname));
}

// Nur Rechte und Module: dieselben Funktionen berechnen auch die Vorschau «Ansehen als …» (Phase 7,
// Vorschau-Dialog im Ordner components/users) - eine Quelle für die echte und die gezeigte Navigation.
// shared_submission_photos (Phase 5) optional: die Vorschau «Ansehen als» (Phase 7) kennt es nicht
export type NavSession = Pick<SessionInfo, "permissions" | "current_tenant"> & Partial<Pick<SessionInfo, "shared_submission_photos">>;

/**
 * Seitenleiste nach Tätigkeiten (Design «hocX Einstellungen», 2026-11): Übersicht und Meine
 * Aufgaben ohne Gruppe, dann Sitzungen, Aufgaben, Kasse, Ablage. Einstellungen stehen nicht mehr
 * in der Leiste, sondern hinter dem Knopf «Einstellungen» über der Benutzerkarte (buildSettingsNav,
 * Übersicht /settings). Die Adressen der Seiten sind dieselben wie vorher. Rechte wie bisher.
 */
export function buildNav(session: NavSession | null): NavGroup[] {
  const readsFinances = can(session, "finances.read");
  // Bussen ein-/ausschaltbar (1.15): ohne Bussen-System kein Eintrag «Bussen»
  const showsFines = finesEnabled(session);

  // `match` lists the sibling routes that share a section's tab strip (see RouteTabs), so the
  // section stays highlighted while one of its other tabs is open.
  const groups: NavGroup[] = [
    {
      titleKey: null,
      links: [
        { href: "/", labelKey: "dashboard", icon: "dashboard", match: ["/statistics"], exact: true },
        { href: "/my-tasks", labelKey: "myTasks", icon: "todos" },
        // Meine Zeit (1.19 P7): nur mit gebuchter Zeiterfassung und einem Zeit-Recht; Freigaben/Auswertung als Reiter
        ...(featureAccess(session, "time_tracking") !== "none" && (can(session, "time.track") || can(session, "time.approve") || can(session, "time.read_all"))
          ? [{ href: "/time", labelKey: "myTime", icon: "time" as const }]
          : []),
        // «Meine Termine» (1.16) ist in die Übersicht integriert (Design 1.18: An-/Abmeldung als
        // Aufgabe in «Meine Pendenzen», Status in «Termine & Fristen») - kein eigenes Menü mehr.
      ],
    },
    {
      titleKey: "groups.sessions",
      links: [
        { href: "/protocols", labelKey: "protocols", icon: "protocols" },
        // Leseansicht für meetings.read, Bearbeiten nur mit meetings.edit (Seite selbst prüft).
        ...(can(session, "meetings.read") ? [{ href: "/events", labelKey: "calendar", icon: "events" as const }] : []),
        { href: "/agenda", labelKey: "agenda", icon: "agenda" },
      ],
    },
    {
      titleKey: "groups.tasks",
      links: [
        { href: "/todos", labelKey: "todos", icon: "todos" },
        // Lesezugang für Prüfer und Leser (Phase 4); die Liste filtert das Backend nach Reichweite
        ...(can(session, "submissions.read") ? [{ href: "/submission-assignments", labelKey: "submissions", icon: "submissions" as const }] : []),
      ],
    },
    {
      // Projekte (1.19 P2): eigene Gruppe; im Verein ohne Zeiterfassung/Verrechnung heisst die Liste «Anlässe»
      titleKey: "groups.projects",
      links: can(session, "projects.read")
        ? [{ href: "/projects", labelKey: isEventView(session) ? "projectsEvents" : "projects", icon: "projects" as const, exclude: ["/projects/settings"] }]
        : [],
    },
    {
      titleKey: "groups.cash",
      links: readsFinances
        ? [
            { href: "/finances", labelKey: "financeAccounts", icon: "finances", crumbs: { "/finances/years": "financeYears", "/finances/reports": "financeReports", "/finances/budget": "financeBudget", "/finances/project-budget": "financeProjectBudget", "/finances/task-package-budget": "financeTaskPackageBudget", "/finances/bank": "financeBank", "/finances/assets": "financeAssets", "/finances/handover": "financeHandover", "/finances/payment-orders": "financePaymentOrders", "/finances/invoices": "financeInvoices", "/finances/dues": "financeDues", "/finances/project-billing": "financeProjectBilling", "/finances/accounts": "financeChart", "/finances/journal": "financeJournal", "/finances/archive": "financeArchive" } },
            ...(showsFines ? [{ href: "/fines", labelKey: "fines", icon: "fines" as const }] : []),
          ]
        : [],
    },
    {
      titleKey: "groups.storage",
      links: [
        ...(can(session, "participants.read") ? [{ href: "/participants", labelKey: "participants", icon: "participants" as const }] : []),
        // Geschäftspartner (1.19): partners.read und Feature business_partners (can prüft beides)
        ...(can(session, "partners.read") ? [{ href: "/partners", labelKey: "partners", icon: "partners" as const }] : []),
        // Getrennte Rechte (Plan «Berechtigungen», Phase 3): Ablage, Fotos, öffentlich teilen
        ...(can(session, "files.read") ? [{ href: "/files", labelKey: "files", icon: "files" as const }] : []),
        ...(can(session, "photos.read") ? [{ href: "/photos", labelKey: "photos", icon: "photos" as const, exclude: ["/photos/submissions"] }] : []),
        // Kontext-Freigaben (Phase 5): Fotos aus Abgaben für Konten ohne «Fotos ansehen»
        ...(session?.shared_submission_photos && !can(session, "photos.read") && can(session, "meetings.read")
          ? [{ href: "/photos/submissions", labelKey: "submissionPhotos", icon: "photos" as const }]
          : []),
        ...(can(session, "meetings.edit") ? [{ href: "/lists", labelKey: "lists", icon: "lists" as const }] : []),
      ],
    },
  ];

  return groups.filter((group) => group.links.length > 0);
}

/**
 * Alle Einstellungen, die die Person öffnen darf, in den Gruppen der Übersicht (/settings):
 * Bereiche (Einstellungen eines Arbeitsbereichs), Auftritt, Organisation. Eine Quelle für die
 * Übersicht, die Unternavigation im Einstellungen-Rahmen, die globale Suche und «Mehr» (Mobile).
 */
export function buildSettingsNav(session: NavSession | null): SettingsGroup[] {
  const editsTemplates = can(session, "templates.edit");
  const managesTemplates = can(session, "templates.manage");
  const managesSettings = can(session, "settings.manage");

  const groups: SettingsGroup[] = [
    // Einrichtung (1.11): erste Gruppe mit Badge für offene Schritte. Bleibt auch im Modus «off»
    // erreichbar (dann ohne Badge und Karte); persönliche Schritte ohne settings.manage: /profile/setup.
    {
      titleKey: "groups.setup",
      links: managesSettings ? [{ href: "/tenant-settings/setup", labelKey: "setup", icon: "todos" as const, badge: "setupOpen" as const }] : [],
    },
    {
      titleKey: "groups.settingsAreas",
      links: [
        // Protokollvorlagen mit Bausteinen; der Jahreszyklus braucht templates.manage.
        ...(editsTemplates
          ? [{
              href: "/templates", labelKey: "sessionTemplates", icon: "templates" as const, match: ["/elements", "/cycles"],
              area: { titleKey: "groups.sessions", hrefs: ["/protocols", "/agenda"] },
            }]
          : []),
        // Projektarten (1.19 P2): projects.manage mit gebuchtem Feature (Seite /projects/settings)
        ...(can(session, "projects.manage")
          ? [{ href: "/projects/settings", labelKey: "projectTypes", icon: "projectTypes" as const, area: { titleKey: "groups.projects", hrefs: ["/projects"] } }]
          : []),
        // Termine (1.12): Spezialfelder der Termine, vorher im Organisationsprofil. Zahnrad im
        // Kalender führt hierher (vorher zu den Sitzungsvorlagen, die mit Terminen nichts regeln).
        ...(managesSettings
          ? [{ href: "/tenant-settings/events", labelKey: "eventSettings", icon: "events" as const, area: { titleKey: "groups.sessions", hrefs: ["/events"] } }]
          : []),
        // Personen (1.17, P3): Funktions-Liste wählen (settings.manage und meetings.edit, PUT /api/settings/function-list)
        ...(managesSettings && can(session, "meetings.edit")
          ? [{ href: "/tenant-settings/people", labelKey: "peopleSettings", icon: "participants" as const }]
          : []),
        ...(managesTemplates
          ? [{ href: "/task-packages", labelKey: "taskPackages", icon: "cycles" as const, area: { titleKey: "groups.tasks", hrefs: ["/todos", "/submission-assignments"] } }]
          : []),
        // Tarife, Anwesenheit, Pendenzen-Regeln: mit finances.read und Feature finance, nur mit
        // eingeschaltetem Bussen-System (1.15).
        ...(can(session, "finances.read") && featureAccess(session, "finance") !== "none" && finesEnabled(session)
          ? [{ href: "/fine-settings", labelKey: "fineSettings", icon: "fines" as const, area: { titleKey: "groups.cash", hrefs: ["/finances", "/fines"] } }]
          : []),
        // Finanzen (1.12): Währung, vorher im Organisationsprofil; das Finanzpaket (1.13 ff.)
        // erweitert die Seite. settings.manage und Feature finance (auch nur lesend: Seite zeigt
        // dann den Hinweis und keinen Speichern-Knopf).
        ...(managesSettings && featureAccess(session, "finance") !== "none"
          ? [{ href: "/tenant-settings/finance", labelKey: "financeSettings", icon: "finances" as const, area: { titleKey: "groups.cash", hrefs: ["/finances", "/fines"] } }]
          : []),
        // Zeit (1.19 P7): Tätigkeiten, Sätze, Rundung, Monatssperre - «Zeiterfassung einrichten» und Feature
        ...(can(session, "time.manage") && featureAccess(session, "time_tracking") !== "none"
          ? [{ href: "/tenant-settings/time", labelKey: "timeSettings", icon: "timeSettings" as const, area: { titleKey: "myTime", hrefs: ["/time"] } }]
          : []),
        ...(can(session, "access.manage")
          ? [{ href: "/users", labelKey: "users", icon: "users" as const, area: { titleKey: "participants", hrefs: ["/participants"] } }]
          : []),
        // Suche (Synonyme) für Fotos und Ablage: Vereinseinstellung (settings.manage)
        ...(managesSettings
          ? [{ href: "/tenant-settings/search", labelKey: "searchSynonyms", icon: "search" as const, area: { titleKey: "groups.storage", hrefs: ["/files", "/photos"] } }]
          : []),
        // Externe Quellen (eCamp, 1.7): Aktivitäten für Fotos, eigenes Recht integrations.manage
        ...(can(session, "integrations.manage")
          ? [{ href: "/tenant-settings/external-sources", labelKey: "externalSources", icon: "plug" as const, area: { titleKey: "groups.storage", hrefs: ["/photos"] } }]
          : []),
      ],
    },
    {
      titleKey: "groups.appearance",
      links: [
        ...(editsTemplates
          ? [
              { href: "/documents", labelKey: "documentTemplates", icon: "documents" as const, exclude: ["/documents/brand", "/documents/assets"] },
              { href: "/documents/brand", labelKey: "documentBrand", icon: "studio" as const, match: ["/documents/assets"] },
            ]
          : []),
        ...(managesSettings
          ? [{ href: "/tenant-settings/domains", labelKey: "domainsAndVerification", icon: "globe" as const, match: ["/tenant-settings/verification"] }]
          : []),
      ],
    },
    {
      titleKey: "groups.organisation",
      links: [
        ...(managesSettings
          ? [
              { href: "/tenant-settings", labelKey: "organisationProfile", icon: "building" as const, exact: true },
              { href: "/tenant-settings/abo", labelKey: "subscriptionAndUsage", icon: "gauge" as const },
              { href: "/tenant-settings/privacy", labelKey: "privacy", icon: "shield" as const, match: ["/tenant-settings/retention"] },
              { href: "/tenant-settings/links", labelKey: "publicLinks", icon: "link" as const },
            ]
          : []),
        // Claude-Zugriff (1.8, MCP-Connector nur lesend): eigenes buchbares Feature. Der Eintrag steht
        // auch ohne Feature da (Design «Claude-Zugriff», Zustand «Nicht im Abo»): die Seite zeigt dann
        // den Hinweis mit Link auf «Abo & Nutzung» im Einstellungsrahmen statt ohne Navigation.
        ...(managesSettings ? [{ href: "/tenant-settings/claude", labelKey: "claudeAccess", icon: "spark" as const }] : []),
        // KI-Assistent (1.16, A1 Hilfe): Opt-in der Organisation, Seite zeigt ohne Feature den Hinweis
        ...(managesSettings ? [{ href: "/tenant-settings/assistant", labelKey: "assistant", icon: "assistant" as const }] : []),
        ...(can(session, "sharing.public") ? [{ href: "/shared-links", labelKey: "sharedLinks", icon: "share" as const }] : []),
        // Aktivitätsprotokoll ist ein eigenes Recht (activity.read, Plan «Berechtigungen» Phase 3)
        ...(can(session, "activity.read") ? [{ href: "/tenant-settings/activity", labelKey: "activity", icon: "history" as const }] : []),
        // Sicherheit & Anmeldungen: eigenes Recht security.read (Standardrolle admin, Admin-Redesign Phase E)
        ...(can(session, "security.read") ? [{ href: "/tenant-settings/security", labelKey: "securityLogins", icon: "lock" as const }] : []),
      ],
    },
  ];
  return groups.filter((group) => group.links.length > 0);
}

/** Die Einstellung, zu der `pathname` gehört (oder null). /settings selbst ist die Übersicht. */
export function activeSettingsLink(settings: SettingsGroup[], pathname: string): SettingsLink | null {
  for (const group of settings) {
    const link = group.links.find((candidate) => isNavLinkActive(candidate, pathname));
    if (link) return link;
  }
  return null;
}

/** Übersicht oder eine Einstellungsseite: Knopf «Einstellungen» aktiv, Einstellungen-Rahmen. */
export function isSettingsPath(settings: SettingsGroup[], pathname: string): boolean {
  return pathname === SETTINGS_HREF || activeSettingsLink(settings, pathname) !== null;
}

export type RelatedNavLink =
  | { kind: "settings"; link: NavLink }
  | { kind: "area"; groupTitleKey: string; link: NavLink };

/**
 * Querverweis für die Kopfzeile: auf einer Seite eines Arbeitsbereichs dessen Einstellung (Zahnrad),
 * auf einer Einstellung der Chip «← Zurück zu <Bereich>». Nur, was die Person auch öffnen darf
 * (buildNav/buildSettingsNav filtern nach Rechten).
 */
export function relatedNavLink(groups: NavGroup[], settings: SettingsGroup[], pathname: string): RelatedNavLink | null {
  const areaLinks = groups.flatMap((group) => group.links);
  for (const link of settings.flatMap((group) => group.links)) {
    if (!link.area) continue;
    const targets = link.area.hrefs.flatMap((href) => areaLinks.filter((candidate) => candidate.href === href));
    if (targets.length === 0) continue;
    if (isNavLinkActive(link, pathname)) {
      return { kind: "area", groupTitleKey: link.area.titleKey, link: targets[0] };
    }
    if (targets.some((target) => isNavLinkActive(target, pathname))) {
      return { kind: "settings", link };
    }
  }
  return null;
}
