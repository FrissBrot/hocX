# Regeln: Berechtigungen (RBAC) und Abo-Features

Verbindlich. Aus CLAUDE.md ausgelagert (wird bei Routen-, Rechte- und Feature-Arbeit gelesen).

## Berechtigungen / RBAC (verbindlich)

hocX prüft Rechte über systemseitig definierte Berechtigungen, nicht über Rollen-Codes. Ein Konto hat
eine oder mehrere Rollen seines Mandanten (`tenant_role`, `user_role`); vier Standardrollen
(`admin`, `writer`, `kassier`, `reader`) legt ein Trigger für jeden Mandanten an, `admin` hat immer
alle Berechtigungen. Details: `docs/RBAC_ARCHITECTURE_PROPOSAL.md`.

- Quelle der Berechtigungen ist ausschliesslich `permissions/catalog.json` → `python3 scripts/sync-permission-catalog.py`
  (generiert `backend/app/core/permissions_generated.py` und `frontend/lib/permissions.generated.ts`, nie von Hand
  editieren; CI prüft mit `--check`).
- Backend: `require_permission(user, P.X)` im Routenrumpf, `user.can(P.X)` für Verzweigungen. Frontend nur zur
  Benutzerführung: `can(session, "x.y")` aus `frontend/lib/permissions.ts`. Nie `"admin"`/`"writer"` vergleichen.
- Neue Berechtigung: Katalog ergänzen, Sync, Migration fügt sie in `permission` ein und den passenden
  Standardrollen hinzu (auch in `hocx_seed_tenant_roles`), Übersetzungen `roles.permissions.<bereich>.<aktion>.label/description`
  in allen Locales.
- Rollen ändern/zuweisen nur über `services/role_service.py` (Schutzregeln, Savepoint-Guard).
- Durchgesetzt wird das automatisch:
  - `check-security-rules.py` (Hook, Pre-Commit, CI) meldet Rollen-Code-Vergleiche
    (`role-code-comparison`) und Schreibzugriffe auf Rollentabellen ausserhalb von `role_service.py`
    (`role-write-outside-role-service`). Ausnahme nur begründet mit `# rbac-ok: <Begründung>`.
  - `sync-permission-catalog.py --check` verlangt zu jedem Key Übersetzungen in allen Locales, eine
    Migration und mindestens eine Prüfung im Backend.
  - `tests/test_route_permission_inventory.py` schlägt fehl, wenn eine Route keine Prüfung hat.
- **Rechte-Übersicht:** `permissions/route-map.json` (Route → geprüfte Berechtigung) wird generiert
  und eingecheckt. Nach jeder Änderung an Routen oder Prüfungen `python3 scripts/sync-route-permissions.py`
  ausführen; CI und Pre-Commit prüfen mit `--check`. Den Diff dieser Datei vor dem Commit bewusst
  lesen: eine wegfallende `requires`-Prüfung oder eine neue `note`-Ausnahme gehört begründet in die
  Commit-Nachricht.
- Wöchentlich prüft `.github/workflows/rbac-audit.yml` den Stand von `main` erneut (RBAC-, RLS- und
  Inventar-Tests, ganze Suite im RLS-Testmodus, E2E `rbac-roles`, Übersicht und Katalog); jede PR
  prüft eine Teilmenge im RLS-Testmodus (CI-Job `backend-rls`, Liste `RLS_PR_TESTS` in `ci.yml`).

## Abo-Features / Entitlements (verbindlich)

Buchbare Produkt-Features (was ein Mandant im Abo hat) sind von Berechtigungen (was ein Benutzer darf)
getrennt. Details: `docs/FEATURE_ENTITLEMENT_ARCHITECTURE.md`, Produktstruktur: `docs/PRODUCT_MODULE_ARCHITECTURE.md`.

- Einzige Quelle ist `permissions/features.json` → `python3 scripts/sync-feature-catalog.py` (generiert
  `backend/app/core/features_generated.py` und `frontend/lib/features.generated.ts`; CI und Pre-Commit prüfen mit `--check`).
- Backend: nach `require_permission` zusätzlich `require_feature(user, F.X, write=...)`; `write=False` nur für reine
  Lese-Endpunkte (gilt dann auch im Nur-Lesen-Zustand nach einem Downgrade). Hintergrundjobs prüfen
  `tenant_feature.access == 'full'` selbst. Frontend nur zur Benutzerführung: `featureAccess(session, "x")`.
- Neues Feature: Eintrag in `features.json`, Sync, Migration (Tabelle `feature`, Bestandsschutz-Backfill für bestehende
  Mandanten, `plan_feature`), Prüfungen, Übersetzungen `common.features.<code>` und `common.featureDescriptions.<code>` in allen Locales (Vorrang vor den deutschen DB-Werten, `lib/feature-labels.ts`).
- Downgrade löscht nie Daten: `downgrade: read_only` (lesen ja, ändern nein) oder `blocked` (nur für Dienste wie Domains).
- Keine Feature-Flags für einzelne Buttons oder Einstellungen; Grundfunktionen (Datenschutz, Export, Standardrollen) nie an ein Abo binden.
