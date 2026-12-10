import path from "node:path";
import { defineConfig, devices, type Project } from "@playwright/test";
import { otherShardSpecs, parseShard } from "./e2e/shard";

// Specs, die Datei-Importe des Demo-Mandanten anlegen und abbrechen, und Specs der externen Quellen:
// ein gemeinsames Projekt «tenant-integrations» mit einem Worker, also nacheinander.
const IMPORT_SPECS = /(file-import|cloud-import-[a-z]+)\.spec\.ts/;
const SOURCE_SPECS = /external-sources-[a-z]+\.spec\.ts/;
// Einrichtung (Assistent, Einstellungen, Altbestand, Team-Erinnerung): alle lesen und ändern den
// mandantenweiten Einrichtungsstand des Demo-Mandanten - ein Worker, nacheinander (Projekt «tenant-setup»).
const SETUP_SPECS = /setup-(wizard|settings|legacy|team-remind)\.spec\.ts/;
// Specs, die den Writer (und den Admin) ab- und wieder anmelden: parallel dazu verloren andere Specs
// mit demselben Konto ihre Sitzung. Deshalb allein und nacheinander am Ende (Projekt «tenant-sessions»).
const SESSION_SPECS = /(security-devices|known-device-relogin|session-switch-history)\.spec\.ts/;
// Password Spraying vom Testrunner aus: danach sperrt die Risikoprüfung Anmeldungen per Passwort von
// dieser Quelle für 15 min (login_denied). Parallel dazu scheiterten Specs, die sich per Passwort neu
// anmelden (session-switch-history) - deshalb erst ganz am Schluss.
const SPRAYING_SPECS = /security-incidents-17\.spec\.ts/;
// Specs, die mandantenweite Einstellungen, Plan/Features, Rollen, Einrichtung oder Sitzungen ändern,
// sollen den Fixture «isolated-tenant» (e2e/isolated-tenant.ts) mit eigenem Mandanten nutzen und
// brauchen dann keinen eigenen Platz in der Reihenfolge (dashboard-widgets-1-12, kasse,
// permission-display-1122, setup-wizard, storage-usage-1-11 laufen deshalb im normalen Projekt).
// CI-Shards (E2E_SHARD=k/n, je Shard ein eigener Stack): fremde Spec-Dateien ausblenden, siehe e2e/shard.ts.
const OTHER_SHARDS = otherShardSpecs(path.join(__dirname, "e2e"), parseShard(process.env.E2E_SHARD));
const shardIgnore = (...ignore: RegExp[]) => [...ignore, ...(OTHER_SHARDS ? [OTHER_SHARDS] : [])];

const desktop = { ...devices["Desktop Chrome"], storageState: "e2e/.auth/admin.json" };

// Reihenfolge-Projekte am Ende («Nachlauf»): sie ändern den ganzen Demo-Mandanten und dürfen deshalb
// erst laufen, wenn alles andere fertig ist. Mit `dependencies` hängen sie an einem roten Spec fremder
// Projekte (Playwright überspringt abhängige Projekte als «did not run»). Deshalb läuft die Suite in
// Phasen (e2e/run-phases.sh): E2E_PHASE=main (alles ausser dem Nachlauf) und danach je Nachlauf-Projekt
// ein eigener Aufruf E2E_PHASE=tail:<Projekt> - unabhängig vom Ergebnis der vorherigen Phase.
// Ohne E2E_PHASE (Aufruf von Hand, Einzel-Specs) gelten die `dependencies` wie bisher.
export const TAIL_PROJECTS = ["tenant-sessions", "tenant-wide", "tenant-quota", "tenant-packages", "tenant-claude", "tenant-nonprofit", "security-spraying"];

const projects: Project[] = [
  { name: "setup", testMatch: /auth\.setup\.ts/ },
  { name: "chromium", use: desktop, dependencies: ["setup"], testIgnore: shardIgnore(/auth\.setup\.ts/, /feature-gating\.spec\.ts/, /storage-quota\.spec\.ts/, /storage-packages\.spec\.ts/, /claude-access\.spec\.ts/, /nonprofit\.spec\.ts/, IMPORT_SPECS, SOURCE_SPECS, SETUP_SPECS, SESSION_SPECS, SPRAYING_SPECS) },
  // Datei-Import (ZIP/Ordner und Cloud-Quellen) und externe Quellen (eCamp, Feiertage): ein Import je
  // Mandant gleichzeitig, jede Import-Spec bricht zu Beginn offene Importe ab, und beide Quellen-Specs
  // räumen zu Beginn Verbindungen des Demo-Mandanten auf. Ein Worker für alle, parallel zu «chromium».
  { name: "tenant-integrations", use: desktop, dependencies: ["setup"], testIgnore: shardIgnore(), testMatch: [IMPORT_SPECS, SOURCE_SPECS], workers: 1 },
  { name: "tenant-setup", use: desktop, dependencies: ["setup"], testIgnore: shardIgnore(), testMatch: SETUP_SPECS, workers: 1 },
  // --- Nachlauf (siehe TAIL_PROJECTS) ---
  { name: "tenant-sessions", use: desktop, dependencies: ["chromium", "tenant-integrations", "tenant-setup"], testIgnore: shardIgnore(), testMatch: SESSION_SPECS, workers: 1 },
  // feature-gating.spec.ts schaltet alle Module des gemeinsamen Demo-Mandanten kurz ab. Parallel
  // zu anderen Specs liefen deren Abgabebox-/Finanz-Aufrufe dann zufaellig in 403 (z.B.
  // captcha-verify in abgabebox-photo-album-sync.spec.ts) - deshalb erst nach allen anderen.
  { name: "tenant-wide", use: desktop, dependencies: ["tenant-sessions"], testIgnore: shardIgnore(), testMatch: /feature-gating\.spec\.ts/ },
  // storage-quota.spec.ts setzt den Demo-Mandanten auf einen knappen Plan, storage-packages.spec.ts
  // weist ihm Zusatzspeicher zu - beide ändern dasselbe Kontingent. Parallel zueinander (oder zu
  // Upload-Specs) sah jede die Änderung der anderen (400 erwartet, 201 erhalten bzw. falsches
  // Kontingent). Deshalb nacheinander und erst nach allen anderen.
  { name: "tenant-quota", use: desktop, dependencies: ["tenant-wide"], testIgnore: shardIgnore(), testMatch: /storage-quota\.spec\.ts/ },
  { name: "tenant-packages", use: desktop, dependencies: ["tenant-quota"], testIgnore: shardIgnore(), testMatch: /storage-packages\.spec\.ts/ },
  // Claude-Zugriff schaltet Feature, Plattform-Schalter und Vereinseinstellung des Demo-Mandanten um
  // (wie feature-gating): eigenes Projekt nach allen anderen, ein Worker.
  { name: "tenant-claude", use: desktop, dependencies: ["tenant-packages"], testIgnore: shardIgnore(), testMatch: /claude-access\.spec\.ts/, workers: 1 },
  // hocX Nonprofit wechselt Plan und Verifizierung des Demo-Mandanten (räumt danach auf): ein Worker.
  { name: "tenant-nonprofit", use: desktop, dependencies: ["tenant-claude"], testIgnore: shardIgnore(), testMatch: /nonprofit\.spec\.ts/, workers: 1 },
  // Password Spraying (security-incidents-17): sperrt danach Passwort-Anmeldungen der Quelle - zuletzt.
  { name: "security-spraying", use: desktop, dependencies: ["tenant-nonprofit"], testIgnore: shardIgnore(), testMatch: SPRAYING_SPECS, workers: 1 },
];

// Phase wählen: siehe TAIL_PROJECTS.
function projectsForPhase(all: Project[], phase: string | undefined): Project[] {
  if (!phase) return all;
  if (phase === "main") {
    return all.filter((project) => !TAIL_PROJECTS.includes(project.name ?? ""));
  }
  const match = /^tail:(.+)$/.exec(phase);
  const tail = match ? all.find((project) => project.name === match[1] && TAIL_PROJECTS.includes(match[1])) : undefined;
  if (!tail) throw new Error(`E2E_PHASE=${JSON.stringify(phase)}: erwartet main oder tail:<Nachlauf-Projekt aus TAIL_PROJECTS>`);
  // Allein, ohne dependencies: die Anmeldedateien in e2e/.auth stammen aus der Phase «main».
  return [{ ...tail, dependencies: [] }];
}

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  timeout: 45_000,
  // Lokal laufen Stack (Dev-Server mit Kompilierung, ClamAV, Worker) und Browser auf demselben Host:
  // mit 4 Workern auf 8 Kernen stand der Renderer zeitweise >30 s still (Tastendruck kam nie an,
  // Antworten über 15 s) - Fehler nur aus Zeitmangel. scripts/e2e.sh setzt E2E_WORKERS (Standard 2,
  // wie ein GitHub-Runner mit 4 Kernen ohnehin bekommt); ohne Variable entscheidet Playwright.
  workers: process.env.E2E_WORKERS ? Number(process.env.E2E_WORKERS) : undefined,
  // Erwartungen warten in der CI bis 15 s (Standard 5 s): der Server-Render einer Seite oder eine
  // gemockte/echte Netzantwort braucht auf dem GitHub-Runner gelegentlich länger. Gezieltes Warten auf
  // die Antwort (waitForResponse, expect.poll) bleibt in den Specs; keine pauschalen 30 s.
  expect: { timeout: process.env.CI ? 15_000 : 5_000 },
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["html", { open: "never", outputFolder: process.env.E2E_REPORT_DIR ?? "playwright-report" }]] : "list",
  use: {
    baseURL: process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:13000",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "retain-on-failure",
    permissions: ["clipboard-read", "clipboard-write"],
    // Der ganze Suite-Text ist auf Deutsch verdrahtet (siehe z.B. abgabe-links.spec.ts:
    // "Nicht gefunden"). Vor next-intl gab es keine andere Sprache; seit next-intl faellt eine
    // Seite ohne gespeicherte Praeferenz/Cookie auf die Browser-Sprache zurueck (CLAUDE.md,
    // i18n-Abschnitt, Stufe 3) - Playwrights Default-Locale ist Englisch, was unauthentifizierte
    // Kontexte (kein gespeicherter preferred_language-Cookie) plötzlich auf Englisch rendern
    // liess. browser.newContext() ohne eigenes `locale` erbt dieses Projekt-Default (siehe
    // navigation.spec.ts zum selben Mechanismus bei storageState), fixt also auch die Faelle in
    // abgabe-links.spec.ts/abgabebox-photo-album-sync.spec.ts, die ihren eigenen Kontext fuer die
    // oeffentliche Abgabebox-Seite aufmachen.
    locale: "de-CH",
  },
  projects: projectsForPhase(projects, process.env.E2E_PHASE),
  outputDir: process.env.E2E_OUTPUT_DIR ?? "test-results/playwright",
});
