// Welche Katalog-Namespaces (messages/<locale>/<namespace>.json) an den Client gehen.
//
// Hintergrund: Frueher hat das Root-Layout den kompletten Katalog (alle Namespaces, fuer `de`
// rund 420 KB JSON) per NextIntlClientProvider in jede Seite serialisiert - auch auf /login.
// Jetzt liefert das Root-Layout nur ROOT_NAMESPACES; jeder Bereich (Routensegment) legt in
// seinem layout.tsx per <AreaIntlProvider area="..."> die Namespaces nach, die seine
// Client-Komponenten brauchen (siehe components/i18n/area-intl-provider.tsx).
//
// Wichtig: Ein verschachtelter NextIntlClientProvider ERSETZT die Messages des aeusseren, er
// ergaenzt sie nicht. AreaIntlProvider uebergibt deshalb immer GLOBAL_NAMESPACES plus die
// Bereichs-Namespaces.
//
// Pflege: Wer in einer Komponente einen neuen Namespace per useTranslations einfuehrt, muss sicherstellen, dass er
// auf jeder Route, auf der die Komponente rendert, hier eingetragen ist. message-scopes.test.ts
// prueft das automatisch (statische Import-Analyse ab jeder page.tsx) und meldet fehlende
// Namespaces mit Route und Datei. Im Zweifel einen Namespace lieber zu viel eintragen - ein
// fehlender fuehrt zur Laufzeit zu MISSING_MESSAGE (sichtbarer Schluessel statt Text).

// Namespaces, die app-weit gebraucht werden: App-Shell (Navigation, Mobile-Shell,
// Sitzungsablauf, Einstellungen/Profil), gemeinsame Bausteine (Dialoge, Toasts, Fehlertexte),
// Login/Auth, Wartungs- und Ueberlast-Seiten.
export const GLOBAL_NAMESPACES = [
  // KI-Assistent (1.16): Knopf und Schublade in der Kopfzeile jeder Seite, Suche «Assistent fragen»
  "assistant",
  "auth",
  "common",
  // Termin-Import (1.19 I1-I4): Vorschau, Rückfragen und Karten - auch im Assistent-Dock auf jeder Seite
  "eventImport",
  // Benachrichtigungen (1.11): Glocke in der Kopfzeile jeder Seite
  "inbox",
  "maintenance",
  // Mitglieder über den Assistenten (1.20 I8): Vorschlag und Vorschau im Dock auf jeder Seite, Importe der Personenseite
  "memberImport",
  "mobile",
  "nav",
  "overload",
  "search",
  "security",
  "settings",
] as const;

// Zusaetzliche Namespaces pro Bereich (immer zusammen mit GLOBAL_NAMESPACES ausgeliefert).
// Schluessel = Bereichsname, wie er in <AreaIntlProvider area="..."> steht.
export const AREA_NAMESPACES = {
  admin: [
    "admin",
    "adminAnalytics",
    "adminBackups",
    "adminCashflow",
    "adminMaintenance",
    "adminOverview",
    "adminSecurity",
    "adminShell",
    "adminStorage",
    "adminTenantDetail",
    "files",
    "storage",
  ],
  // Unterbereich von admin: das Document Studio ist gross und wird nur hier gebraucht.
  adminDocumentTemplates: [
    "admin",
    "adminAnalytics",
    "adminBackups",
    "adminCashflow",
    "adminMaintenance",
    "adminOverview",
    "adminSecurity",
    "adminShell",
    "adminStorage",
    "adminTenantDetail",
    "documentStudio",
    "files",
    "storage",
  ],
  // Unterbereich von admin: Plattform-Übersicht der Datei-Importe nutzt Quellen-/Statusnamen des Wizards.
  adminCloudImports: [
    "admin",
    "adminAnalytics",
    "adminBackups",
    "adminCashflow",
    "adminMaintenance",
    "adminOverview",
    "adminSecurity",
    "adminShell",
    "adminStorage",
    "adminTenantDetail",
    "fileImport",
    "files",
    "storage",
  ],
  agenda: ["agenda", "protocols"],
  // Mein Profil › Verbindungen (app/profile/connections, früher /connections) und die öffentliche
  // Seite /connections/apple-profile: Kalender-Abos, Apple Erinnerungen, Claude
  connections: ["claudeAccess", "connections", "contactDetails"],
  // Zustimmungsseite «Claude verbinden» (app/claude-connect)
  claudeConsent: ["claudeAccess"],
  // Startseite (app/page.tsx): Dashboard-Kacheln und Mobile-Dashboard.
  // Einrichtungskarte (1.11): setup (Schritte), setupOverview (Karte)
  dashboard: ["connections", "dashboard", "events", "finances", "protocols", "setup", "setupOverview", "statistics", "todos"],
  documents: ["documentPdf", "documentStudio", "files", "photos", "protocols", "sharedLinks", "templates", "uploads"],
  elements: ["documentStudio", "files", "photos", "protocols", "sharedLinks", "submissionAssignments", "templates", "uploads"],
  // importFormat: «Beispiel anzeigen» im Tabellen-Import (components/import/import-format-example.tsx)
  // todoTakeover: «Pendenzen aus früherem Termin übernehmen» im Termin-Dialog (1.20)
  events: ["connections", "documentStudio", "events", "files", "importFormat", "meetingDispatch", "todoTakeover"],
  // Termine › Aktivitäten (app/events/activities, 1.12): Liste aus dem Fotobereich
  eventActivities: ["connections", "documentStudio", "events", "files", "photos", "sharedLinks", "uploads"],
  files: ["files", "sharedLinks", "uploads"],
  // Upload-Verlauf der Ablage (app/files/uploads): Vorgangsdetail bettet das Fotoraster ein.
  fileUploads: ["files", "photos", "protocols", "sharedLinks", "uploads"],
  // Datei-Import (app/files/import): Wizard, Regeln, Bericht.
  fileImport: ["fileImport", "files", "sharedLinks"],
  finances: ["documentStudio", "files", "finances"],
  // importFormat: «Beispiel anzeigen» im Listen-Import (components/import/import-format-example.tsx)
  lists: ["documentStudio", "events", "files", "importFormat", "lists", "listsCircles", "listsFromFile", "protocols"],
  // contactDetails: Karte «Kontaktdaten» der Personenseite (1.17)
  participants: ["contactDetails", "files", "participants", "roles", "sharedLinks", "users"],
  // Benutzer-, Rollen-, Zyklen- und Freigabeverwaltung teilen sich dieselben Bausteine.
  people: ["classification", "cycles", "readingCircles", "roles", "sharedLinks", "users"],
  photos: ["files", "photos", "protocols", "sharedLinks", "uploads"],
  // Projekte (1.19 P2/P4): Liste und Projektakte; Reiter «Finanzen» bettet die Nachkalkulation (finances) ein
  // time: Reiter «Zeit» der Projektakte bettet components/time/project-time-panel.tsx ein (1.19 P7)
  projects: ["documentStudio", "files", "finances", "projects", "time"],
  protocols: [
    "agenda",
    "documentStudio",
    "events",
    "files",
    "finances",
    "lists",
    // Versand-Dialog (1.19 D3): «Protokoll versenden», Abschlussdialog «Jetzt versenden»
    "meetingDispatch",
    "protocols",
    "submissionAssignments",
    "templates",
    // Termin-Dialog (Übernahme, 1.20) und «Übernommen aus …» im Pendenz-Popup
    "todoTakeover",
    "todos",
  ],
  // Mein Profil › Einrichtung (app/profile/setup): persönliche Schritte (1.11)
  profileSetup: ["contactDetails", "setup", "setupOverview"],
  // Mein Profil (app/profile): Kontaktdaten unter «Angaben» (1.17); Unterbereiche mit eigenem Provider
  // (Verbindungen, Einrichtung) führen den Namespace ebenfalls, weil ihr Provider diesen ersetzt
  profile: ["contactDetails"],
  // Einrichtungs-Assistent (app/setup): eigene Texte plus die eingebetteten Bausteine (documentStudio: Erscheinungsbild 1.13)
  setup: ["cycles", "documentStudio", "events", "importFormat", "participants", "protocols", "roles", "setup", "taskPackages", "tenantSettings"],
  share: ["share"],
  statistics: ["documentStudio", "statistics"],
  // Öffentliche Seite «An- oder abmelden» (app/termin, 1.19 D1): persönlicher Link ohne Login
  eventRsvp: ["eventRsvp"],
  expenseLink: ["expenseLink"],
  submissionAccess: ["submissionAccess"],
  submissionAssignments: ["files", "sharedLinks", "submissionAssignments"],
  taskPackages: ["files", "photos", "protocols", "sharedLinks", "taskPackages", "uploads"],
  templates: ["documentPdf", "documentStudio", "eventReminders", "finances", "protocols", "submissionAssignments", "templates"],
  tenantSettings: ["claudeAccess", "cycles", "documents", "eventReminders", "files", "finances", "protocols", "roles", "setup", "setupOverview", "sharedLinks", "storage", "tenantSettings", "time", "users"],
  // todoTakeover: «Übernommen aus …» im Pendenz-Popup (1.20)
  todos: ["connections", "documentStudio", "finances", "protocols", "todoTakeover", "todos", "todosCollective", "todosOwn", "todosCreate"],
  // «Meine Aufgaben» zeigt dieselbe Pendenzen-Ansicht (TodoListView personal)
  myTasks: ["approvals", "connections", "expenses", "documentStudio", "finances", "protocols", "todoTakeover", "todos", "todosCollective", "todosOwn", "todosCreate"],
  // «Meine Rechnungen» (F4, 1.18): Rechnungs-Texte liegen im Finanz-Namespace.
  myInvoices: ["finances"],
  // Zeiterfassung (1.19 P7, app/time): «Meine Zeit», Freigaben, Auswertung. Der Reiter «Zeit» der Projektakte
  // (components/time/project-time-panel.tsx) braucht «time» auch im Bereich der Projekte.
  time: ["time"],
  website: ["website"],
  // Datenschutzerklärung, Nutzungsbedingungen und Unterauftragsbearbeiter (app/website/privacy,
  // app/website/terms, app/website/subprocessors)
  websiteLegal: ["legal", "website"],
} as const satisfies Record<string, readonly string[]>;

export type MessageArea = keyof typeof AREA_NAMESPACES;

// Was das Root-Layout ausliefert.
//
// UEBERGANG: Die Protokoll-Routen (app/protocols/**) haben noch kein eigenes layout.tsx mit
// <AreaIntlProvider area="protocols">. Bis es existiert, liefert das Root-Layout deren
// Namespaces mit aus, damit dort nichts fehlt. Sobald app/protocols/layout.tsx angelegt ist,
// hier nur noch GLOBAL_NAMESPACES zurueckgeben (message-scopes.test.ts prueft beides).
export const ROOT_NAMESPACES: readonly string[] = [...GLOBAL_NAMESPACES, ...AREA_NAMESPACES.protocols];

export function areaNamespaces(area: MessageArea): string[] {
  return Array.from(new Set<string>([...GLOBAL_NAMESPACES, ...AREA_NAMESPACES[area]]));
}

// Liefert die Namespaces eines Bereichs nur dann, wenn das Root-Layout sie nicht ohnehin schon
// alle ausliefert - sonst null (kein zusaetzlicher Provider noetig, keine doppelten Messages im
// HTML).
export function extraAreaNamespaces(area: MessageArea): string[] | null {
  const needed = areaNamespaces(area);
  return needed.every((namespace) => ROOT_NAMESPACES.includes(namespace)) ? null : needed;
}

// Waehlt die angegebenen Top-Level-Namespaces aus dem vollen Katalog aus. Fehlende Namespaces
// (z.B. Tippfehler) werden einfach uebergangen; der Test faengt das ab.
export function pickNamespaces(
  messages: Record<string, unknown>,
  namespaces: readonly string[]
): Record<string, unknown> {
  const picked: Record<string, unknown> = {};
  for (const namespace of namespaces) {
    if (namespace in messages) {
      picked[namespace] = messages[namespace];
    }
  }
  return picked;
}
