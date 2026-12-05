import path from "node:path";
import { defineConfig, devices } from "@playwright/test";
import { otherShardSpecs, parseShard } from "./e2e/shard";

// Specs, die Datei-Importe des Demo-Mandanten anlegen und abbrechen (Projekt «tenant-import»).
const IMPORT_SPECS = /(file-import|cloud-import-[a-z]+)\.spec\.ts/;
const SOURCE_SPECS = /external-sources-[a-z]+\.spec\.ts/;
// Password Spraying vom Testrunner aus: danach sperrt die Risikoprüfung Anmeldungen per Passwort von
// dieser Quelle für 15 min (login_denied). Parallel dazu scheiterten Specs, die sich per Passwort neu
// anmelden (session-switch-history) - deshalb erst ganz am Schluss.
const SPRAYING_SPECS = /security-incidents-17\.spec\.ts/;
// Legt Rollen, Konten, Protokolle und Pendenzen an und weist zu (1.12.2): parallel dazu verloren
// Dashboard-Specs ihren Anpassen-Modus durch Live-Aktualisierungen - deshalb nach «chromium», vor
// den Modul-Umschaltern (tenant-wide …) und vor dem Spraying (meldet sich per Passwort an).
const ROLE_DISPLAY_SPECS = /permission-display-1122\.spec\.ts/;
// CI-Shards (E2E_SHARD=k/n, je Shard ein eigener Stack): fremde Spec-Dateien ausblenden, siehe e2e/shard.ts.
const OTHER_SHARDS = otherShardSpecs(path.join(__dirname, "e2e"), parseShard(process.env.E2E_SHARD));
const shardIgnore = (...ignore: RegExp[]) => [...ignore, ...(OTHER_SHARDS ? [OTHER_SHARDS] : [])];

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  timeout: 45_000,
  // Lokal laufen Stack (Dev-Server mit Kompilierung, ClamAV, Worker) und Browser auf demselben Host:
  // mit 4 Workern auf 8 Kernen stand der Renderer zeitweise >30 s still (Tastendruck kam nie an,
  // Antworten über 15 s) - Fehler nur aus Zeitmangel. scripts/e2e.sh setzt E2E_WORKERS (Standard 2,
  // wie ein GitHub-Runner mit 4 Kernen ohnehin bekommt); ohne Variable entscheidet Playwright.
  workers: process.env.E2E_WORKERS ? Number(process.env.E2E_WORKERS) : undefined,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["html", { open: "never" }]] : "list",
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
  projects: [
    { name: "setup", testMatch: /auth\.setup\.ts/ },
    { name: "chromium", use: { ...devices["Desktop Chrome"], storageState: "e2e/.auth/admin.json" }, dependencies: ["setup"], testIgnore: shardIgnore(/auth\.setup\.ts/, /feature-gating\.spec\.ts/, /storage-quota\.spec\.ts/, /storage-packages\.spec\.ts/, /claude-access\.spec\.ts/, /nonprofit\.spec\.ts/, IMPORT_SPECS, SOURCE_SPECS, SPRAYING_SPECS, ROLE_DISPLAY_SPECS) },
    // Datei-Import (ZIP/Ordner und Cloud-Quellen): ein Import je Mandant gleichzeitig, und jede Spec bricht
    // zu Beginn offene Importe ab. Parallel brach file-import.spec den Microsoft-Import der anderen
    // Worker-Instanz ab - deshalb ein Worker für alle Import-Specs (parallel zu «chromium»).
    // Externe Quellen (eCamp, Feiertage): beide räumen zu Beginn Verbindungen des Demo-Mandanten auf,
    // die eCamp-Spec erwartet den leeren Zustand. Parallel löschte sie die Feiertags-Verbindung der
    // anderen Spec mitten im Lauf (1.9-Integration) - deshalb ein Worker für beide.
    { name: "tenant-sources", use: { ...devices["Desktop Chrome"], storageState: "e2e/.auth/admin.json" }, dependencies: ["setup"], testIgnore: shardIgnore(), testMatch: SOURCE_SPECS, workers: 1 },
    { name: "tenant-import", use: { ...devices["Desktop Chrome"], storageState: "e2e/.auth/admin.json" }, dependencies: ["setup"], testIgnore: shardIgnore(), testMatch: IMPORT_SPECS, workers: 1 },
    // feature-gating.spec.ts schaltet alle Module des gemeinsamen Demo-Mandanten kurz ab. Parallel
    // zu anderen Specs liefen deren Abgabebox-/Finanz-Aufrufe dann zufaellig in 403 (z.B.
    // captcha-verify in abgabebox-photo-album-sync.spec.ts) - deshalb erst nach allen anderen.
    // permission-display-1122 (eigene Rollen, Konten, Zuweisungen): nach «chromium», aber vor den
    // Specs, die Module des Mandanten umschalten (braucht das Feature custom_roles)
    { name: "role-display", use: { ...devices["Desktop Chrome"], storageState: "e2e/.auth/admin.json" }, dependencies: ["chromium", "tenant-import"], testIgnore: shardIgnore(), testMatch: ROLE_DISPLAY_SPECS, workers: 1 },
    { name: "tenant-wide", use: { ...devices["Desktop Chrome"], storageState: "e2e/.auth/admin.json" }, dependencies: ["chromium", "tenant-import", "role-display"], testIgnore: shardIgnore(), testMatch: /feature-gating\.spec\.ts/ },
    // storage-quota.spec.ts setzt den Demo-Mandanten auf einen knappen Plan, storage-packages.spec.ts
    // weist ihm Zusatzspeicher zu - beide ändern dasselbe Kontingent. Parallel zueinander (oder zu
    // Upload-Specs) sah jede die Änderung der anderen (400 erwartet, 201 erhalten bzw. falsches
    // Kontingent). Deshalb nacheinander und erst nach allen anderen.
    { name: "tenant-quota", use: { ...devices["Desktop Chrome"], storageState: "e2e/.auth/admin.json" }, dependencies: ["tenant-wide"], testIgnore: shardIgnore(), testMatch: /storage-quota\.spec\.ts/ },
    { name: "tenant-packages", use: { ...devices["Desktop Chrome"], storageState: "e2e/.auth/admin.json" }, dependencies: ["tenant-quota"], testIgnore: shardIgnore(), testMatch: /storage-packages\.spec\.ts/ },
    // Claude-Zugriff schaltet Feature, Plattform-Schalter und Vereinseinstellung des Demo-Mandanten um
    // (wie feature-gating): eigenes Projekt nach allen anderen, ein Worker.
    { name: "tenant-claude", use: { ...devices["Desktop Chrome"], storageState: "e2e/.auth/admin.json" }, dependencies: ["tenant-packages"], testIgnore: shardIgnore(), testMatch: /claude-access\.spec\.ts/, workers: 1 },
    // hocX Nonprofit wechselt Plan und Verifizierung des Demo-Mandanten (räumt danach auf): ein Worker.
    { name: "tenant-nonprofit", use: { ...devices["Desktop Chrome"], storageState: "e2e/.auth/admin.json" }, dependencies: ["tenant-claude"], testIgnore: shardIgnore(), testMatch: /nonprofit\.spec\.ts/, workers: 1 },
    // Password Spraying (security-incidents-17): sperrt danach Passwort-Anmeldungen der Quelle - zuletzt.
    { name: "security-spraying", use: { ...devices["Desktop Chrome"], storageState: "e2e/.auth/admin.json" }, dependencies: ["tenant-nonprofit"], testIgnore: shardIgnore(), testMatch: SPRAYING_SPECS, workers: 1 },
  ],
  outputDir: "test-results/playwright",
});
