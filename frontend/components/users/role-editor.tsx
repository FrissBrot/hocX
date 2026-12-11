"use client";

import { FormEvent, useMemo, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";
import { finesAwareText } from "@/lib/fines-access";

import { Badge } from "@/components/ui/badge";
import { HelpPopover } from "@/components/ui/help-popover";
import { ModalSaveForm } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { useFinesEnabled } from "@/lib/fines";
import { isFinesFeature } from "@/lib/fines-access";
import { SCOPED_PERMISSIONS, expandPermissions, minimalPermissions, resolveScopes, type PermissionScope } from "@/lib/permissions";
import { PERMISSION_AREAS, PERMISSIONS, type PermissionKey } from "@/lib/permissions.generated";
import type { RoleTemplateKey } from "@/lib/role-templates";
import type { RoleRead } from "@/types/api";

// Ausdrücklich gewählte Reichweite je Recht mit Reichweite
export type ScopeMap = Partial<Record<PermissionKey, PermissionScope>>;

export type RoleForm = {
  id?: string;
  name: string;
  description: string;
  // Explizit gewählte Berechtigungen; Implikationen setzt das Formular selbst.
  selected: Set<PermissionKey>;
  // Ausdrücklich gewählte Reichweiten (Migration 0195); implizierte Rechte erben sonst.
  scopes: ScopeMap;
  systemKey: RoleRead["system_key"];
  locked: boolean;
  // MFA für alle Konten mit dieser Rolle (Migration 0192)
  requireMfa: boolean;
  // Aus einer Vorlage vorbelegt (nur Hinweis; die Rolle ist danach unabhängig, Phase 7)
  template?: { key: RoleTemplateKey; omitted: PermissionKey[] };
};


const PERMISSION_FEATURE = new Map(PERMISSIONS.map((permission) => [permission.key, permission.feature]));

export const IMPLIED_BY = new Map<PermissionKey, PermissionKey[]>();
for (const permission of PERMISSIONS) {
  for (const implied of expandPermissions(permission.implies)) {
    IMPLIED_BY.set(implied, [...(IMPLIED_BY.get(implied) ?? []), permission.key]);
  }
}

export type ReaderHint = "both" | "ledger" | "submissions";

/** Hinweis für die Standardrolle «Leser» bestehender Vereine (PBD-001): hat sie noch das ganze
 * Kassenbuch und/oder ALLE Einreichungen (Reichweite «alle»)? Neue Vereine starten ohne beides. */
export function readerDefaultHint(
  systemKey: RoleRead["system_key"],
  permissions: ReadonlySet<string>,
  submissionsScope: PermissionScope | undefined,
): ReaderHint | null {
  if (systemKey !== "reader") return null; // rbac-ok: Hinweis nur zur Standardrolle Leser, keine Rechteprüfung
  const ledger = permissions.has("finances.read");
  const submissions = permissions.has("submissions.read") && submissionsScope !== "assigned";
  if (ledger && submissions) return "both";
  if (ledger) return "ledger";
  return submissions ? "submissions" : null;
}

export function emptyForm(): RoleForm {
  return { name: "", description: "", selected: new Set(), scopes: {}, systemKey: null, locked: false, requireMfa: false };
}

/** Ausdrückliche Reichweiten für das Formular: die der gewählten Rechte, dazu die eines
 * implizierten Rechts nur, wo sie von der geerbten abweicht (sonst ginge z. B. «Abgaben ansehen:
 * alle» neben «Abgaben prüfen: nur zugewiesene» beim Öffnen verloren). */
function explicitScopes(selected: Set<PermissionKey>, stored: RoleRead["scopes"]): ScopeMap {
  const scopes: ScopeMap = {};
  for (const [key, value] of Object.entries(stored ?? {})) {
    if (selected.has(key as PermissionKey)) scopes[key as PermissionKey] = value;
  }
  const inherited = resolveScopes(selected, scopes);
  for (const [key, value] of Object.entries(stored ?? {})) {
    if (inherited.get(key as PermissionKey) !== value) scopes[key as PermissionKey] = value;
  }
  return scopes;
}


/** Formularstand einer bestehenden Rolle (Bearbeiten bzw. Ansehen, wenn gesperrt). */
export function formFromRole(role: RoleRead, canCustomize: boolean): RoleForm {
  const selected = minimalPermissions(role.permissions);
  return {
    id: role.id,
    name: role.name ?? "",
    description: role.description ?? "",
    selected,
    scopes: explicitScopes(selected, role.scopes),
    systemKey: role.system_key,
    locked: role.locked || !canCustomize,
    requireMfa: Boolean(role.require_mfa),
  };
}

type EditorProps = {
  // Ausgangsstand (bestehende Rolle, leer oder aus einer Vorlage); der Editor führt den Entwurf selbst
  initial: RoleForm;
  // Eigene effektive Berechtigungen: nur diese lassen sich vergeben (keine Rechteausweitung).
  actorPermissions: string[];
  // Eigene Rechte nur für zugewiesene Objekte: lassen sich nicht «für alle» vergeben.
  actorAssignedOnly?: string[];
  enabledFeatures: string[];
  onSaved: (role: RoleRead, created: boolean) => void;
  onCancel: () => void;
  // Hinweis oben im Formular (z. B. «gilt für alle Konten der Rolle» im Seitenpanel)
  notice?: ReactNode;
};

/** Formular einer Rolle: Name, Beschreibung, MFA, Rechte je Bereich mit Reichweite. Eigener Baustein, damit
 * die Rollenverwaltung (Dialog) und die Personenseite (Seitenpanel) dieselben Felder, API-Aufrufe
 * (POST/PATCH /api/roles) und Prüfungen (keine Rechte über die eigenen hinaus) nutzen. */
export function RoleEditor({ initial, actorPermissions, actorAssignedOnly = [], enabledFeatures, onSaved, onCancel, notice }: EditorProps) {
  const t = useTranslations("roles");
  const tNav = useTranslations("nav");
  const tSecurity = useTranslations("security");
  const showToast = useToast();
  const [form, setForm] = useState<RoleForm>(initial);
  const [saving, setSaving] = useState(false);
  // Bussen-System aus (1.15): Bussen-Rechte (fines.manage) nicht anzeigen. Sie bleiben in
  // form.selected und gehen beim Speichern unverändert mit - das Backend ersetzt die Rechte einer
  // Rolle durch die gesendeten, ein weggelassenes Recht wäre nach dem Wiedereinschalten verloren.
  const showsFines = useFinesEnabled();
  const permissionVisible = (key: PermissionKey) => showsFines || !isFinesFeature(PERMISSION_FEATURE.get(key));
  const own = useMemo(() => new Set(actorPermissions), [actorPermissions]);
  const ownAssignedOnly = useMemo(() => new Set(actorAssignedOnly), [actorAssignedOnly]);

  const effective = expandPermissions(form.selected);
  const scopes = resolveScopes(form.selected, form.scopes);
  // Keine Rechteausweitung, auch nicht über die Reichweite (Backend: role_service._ensure_subset)
  const exceedsOwn = [...effective].some((key) => !own.has(key) || (ownAssignedOnly.has(key) && scopes.get(key) === "all"));
  const nameMissing = !form.systemKey && form.name.trim() === "";
  const readerFormHint = readerDefaultHint(form.systemKey, effective, scopes.get("submissions.read"));

  function toggle(key: PermissionKey, checked: boolean) {
    setForm((current) => {
      const selected = new Set(current.selected);
      if (checked) selected.add(key);
      else selected.delete(key);
      // Wer ein Recht selbst nur für zugewiesene hat, vergibt es standardmässig ebenso
      const nextScopes = checked && SCOPED_PERMISSIONS.has(key) && ownAssignedOnly.has(key) && !current.scopes[key]
        ? { ...current.scopes, [key]: "assigned" as PermissionScope }
        : current.scopes;
      return { ...current, selected: minimalPermissions(selected), scopes: nextScopes };
    });
  }

  function setScope(key: PermissionKey, scope: PermissionScope) {
    setForm((current) => ({ ...current, scopes: { ...current.scopes, [key]: scope } }));
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (form.locked || nameMissing || saving) return;
    setSaving(true);
    const body = JSON.stringify({
      name: form.name.trim(),
      description: form.description.trim() || null,
      permissions: [...form.selected],
      // Aufgelöste Reichweite aller Rechte mit Reichweite der Rolle (eindeutig, auch für implizierte)
      scopes: Object.fromEntries(scopes),
      require_mfa: form.requireMfa,
    });
    try {
      const saved = form.id
        ? await browserApiFetch<RoleRead>(`/api/roles/${form.id}`, { method: "PATCH", body })
        : await browserApiFetch<RoleRead>("/api/roles", { method: "POST", body });
      showToast(form.id ? t("toasts.saved") : t("toasts.created"), "success");
      onSaved(saved, !form.id);
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("toasts.saveFailed")), "error");
    } finally {
      setSaving(false);
    }
  }

  return (
      <ModalSaveForm className="grid" onSubmit={save}>
        {notice}
        {form.locked ? <StatusBanner tone="info" message={t("lockedHint")} /> : null}
        {!form.locked && exceedsOwn ? <StatusBanner tone="error" message={t("exceedsOwn")} /> : null}
        {readerFormHint ? <StatusBanner tone="info" message={t(`readerHint.form.${readerFormHint}`)} /> : null}
        {form.template ? <StatusBanner tone="info" message={t("templateApplied", { name: t(`templates.${form.template.key}.name`) })} /> : null}
        {form.template && form.template.omitted.some(permissionVisible) ? (
          <StatusBanner
            tone="warning"
            message={t("templateOmitted", { permissions: form.template.omitted.filter(permissionVisible).map((key) => t(`permissions.${key}.label`)).join(", ") })}
          />
        ) : null}
        <div className="two-col">
          <label className="field-stack">
            <span className="field-label">{t("fields.name")}</span>
            <input
              value={form.name}
              disabled={form.locked}
              placeholder={form.systemKey ? tNav(`roles.${form.systemKey}`) : undefined}
              onChange={(event) => setForm({ ...form, name: event.target.value })}
            />
            {form.systemKey && !form.locked ? <span className="field-help">{t("fields.nameHelpSystem")}</span> : null}
          </label>
          <label className="field-stack">
            <span className="field-label">{t("fields.description")}</span>
            <input value={form.description} disabled={form.locked} onChange={(event) => setForm({ ...form, description: event.target.value })} />
          </label>
        </div>

        <label className="profile-toggle">
          <span className="profile-toggle-text">
            <span>{t("fields.requireMfa")}</span>
            <span className="field-help">{t("fields.requireMfaHelp")}</span>
          </span>
          <input type="checkbox" role="switch" checked={form.requireMfa} disabled={form.locked} onChange={(event) => setForm({ ...form, requireMfa: event.target.checked })} />
          <span className="album-picker-switch-track" aria-hidden="true" />
        </label>

        <div className="field-stack">
          <span className="field-label">
            {t("fields.permissions")}{" "}
            <HelpPopover topic={t("fields.permissions")} docs={{ page: "rollen", anchor: "berechtigungen" }}>{t("permissionsHelp")}</HelpPopover>
          </span>
          <div className="roles-permission-areas">
            {PERMISSION_AREAS.filter((area) => PERMISSIONS.some((permission) => permission.area === area && permissionVisible(permission.key))).map((area) => (
              <fieldset key={area} className="roles-permission-area">
                <legend className="roles-area-title">{t(`areas.${area}`)}</legend>
                {PERMISSIONS.filter((permission) => permission.area === area && permissionVisible(permission.key)).map((permission) => {
                  const implied = !form.selected.has(permission.key) && effective.has(permission.key);
                  const checked = form.locked || effective.has(permission.key);
                  const disabled = form.locked || implied || (!checked && !own.has(permission.key));
                  // Ausgeblendete Bussen-Rechte nicht als Quelle nennen
                  const impliers = (IMPLIED_BY.get(permission.key) ?? []).filter((key) => form.selected.has(key) && permissionVisible(key));
                  const scoped = SCOPED_PERMISSIONS.has(permission.key) && checked;
                  // Ein implizierendes Recht mit «alle» lässt sich hier nicht einschränken
                  const scopeFixed = (IMPLIED_BY.get(permission.key) ?? []).some(
                    (key) => effective.has(key) && (!SCOPED_PERMISSIONS.has(key) || scopes.get(key) === "all"),
                  );
                  return (
                    <div key={permission.key} className="roles-permission-entry">
                    <label className={implied ? "roles-permission-option roles-permission-option-implied" : "roles-permission-option"}>
                      <input type="checkbox" checked={checked} disabled={disabled} onChange={(event) => toggle(permission.key, event.target.checked)} />
                      <span className="roles-checklist-text">
                        <span className="roles-checklist-name">
                          {t(`permissions.${permission.key}.label`)}
                          {permission.requiresMfa ? <Badge variant="warning">{t("badges.mfa")}</Badge> : null}
                          {permission.feature && !enabledFeatures.includes(permission.feature) ? <Badge variant="neutral">{t("featureMissing")}</Badge> : null}
                        </span>
                        <span className="field-help">{finesAwareText(t, `permissions.${permission.key}.description`, showsFines)}</span>
                        {!form.locked && !checked && !own.has(permission.key) ? <span className="field-help">{t("notOwnPermission")}</span> : null}
                        {implied && impliers.length > 0 ? (
                          <span className="field-help">{t("impliedBy", { permissions: impliers.map((key) => t(`permissions.${key}.label`)).join(", ") })}</span>
                        ) : null}
                      </span>
                    </label>
                    {scoped ? (
                      <label className="field-stack roles-scope-field">
                        <span className="field-label">{t("scopes.label")}</span>
                        <Select
                          value={scopes.get(permission.key) ?? "all"}
                          disabled={form.locked || scopeFixed}
                          onChange={(event) => setScope(permission.key, event.target.value as PermissionScope)}
                        >
                          <option value="all" disabled={ownAssignedOnly.has(permission.key)}>{t("scopes.all")}</option>
                          <option value="assigned">{t("scopes.assigned")}</option>
                        </Select>
                        {scopeFixed ? <span className="field-help">{t("scopes.fixedHelp")}</span> : null}
                      </label>
                    ) : null}
                    </div>
                  );
                })}
              </fieldset>
            ))}
          </div>
        </div>

        <div className="modal-actions">
          {!form.locked && nameMissing ? <span className="field-help">{t("nameMissing")}</span> : null}
          <button type="button" className="button-ghost" onClick={onCancel}>
            {form.locked ? t("close") : t("cancel")}
          </button>
          {form.locked ? null : (
            <button data-modal-save type="submit" className="button-primary" disabled={nameMissing || exceedsOwn || saving}>
              {t("save")}
            </button>
          )}
        </div>
      </ModalSaveForm>
  );
}
