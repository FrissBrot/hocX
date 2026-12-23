"use client";

import Link from "next/link";
import { useId, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { TenantConnectionsPanel, TenantUsersPanel } from "@/components/claude-access/tenant-claude-tables";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { CopyField } from "@/components/ui/copy-field";
import { Modal } from "@/components/ui/modal";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { Tabs } from "@/components/ui/tabs";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { apiErrorMessage } from "@/lib/api/error-message";
import { saveClaudeTenantSettings } from "@/lib/claude-access/api";
import type {
  ClaudeArea,
  ClaudeTenantConnection,
  ClaudeTenantSettings,
  ClaudeTenantSettingsInput,
  ClaudeTenantUser,
} from "@/lib/claude-access/types";
import { effectiveUserState, isOpenConnection, type Effective } from "@/lib/claude-access/tenant";
import { formatInteger } from "@/lib/utils/format";

/** Stufen der längsten Laufzeit (Design «Claude-Zugriff»); ein anderer gespeicherter Wert kommt dazu. */
const EXPIRY_STEPS = [7, 30, 90, 180, 365];

function toInput(settings: ClaudeTenantSettings): ClaudeTenantSettingsInput {
  return {
    enabled: settings.enabled,
    areas: { ...settings.areas },
    allow_photo_originals: settings.allow_photo_originals,
    user_mode: settings.user_mode,
    max_expiry_days: settings.max_expiry_days,
    force_name_masking: settings.force_name_masking,
  };
}

/** Erweitert der Entwurf die Freigabe? (Einschalten, Bereich, Originale, Modus, längere Frist, Maskierung aus) */
export function widensAccess(before: ClaudeTenantSettingsInput, after: ClaudeTenantSettingsInput): boolean {
  if (!before.enabled && after.enabled) return true;
  if ((Object.keys(after.areas) as ClaudeArea[]).some((area) => after.areas[area] && !before.areas[area])) return true;
  if (after.allow_photo_originals && !before.allow_photo_originals) return true;
  if (after.user_mode === "all_allowed" && before.user_mode === "only_listed") return true;
  if (after.max_expiry_days > before.max_expiry_days) return true;
  return before.force_name_masking && !after.force_name_masking;
}

function SparkleIcon() {
  return (
    <svg width={21} height={21} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9zM19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z" />
    </svg>
  );
}

/** «Was der Claude-Zugriff kann»: ohne Abo und vor der ersten Einrichtung. */
function CapabilityList() {
  const t = useTranslations("claudeAccess.tenant.capabilities");
  return (
    <section className="section-card claude-capabilities" aria-labelledby="claude-capabilities-title">
      <h2 id="claude-capabilities-title" className="claude-card-title">{t("title")}</h2>
      <ol className="claude-capability-list">
        {(["readOnly", "frame", "traceable"] as const).map((key, index) => (
          <li key={key} className="claude-capability">
            <span className="claude-capability-number" aria-hidden="true">{index + 1}</span>
            <span className="claude-capability-text">
              <strong>{t(`${key}.title`)}</strong>
              <span className="muted">{t(`${key}.text`)}</span>
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}

/**
 * Mandant-Einstellungen › Claude-Zugriff (Design «hocX Claude-Zugriff», 1.10): Kopf mit Hauptschalter,
 * Connector-Adresse und Limits; Reiter «Einstellungen» (Obergrenze je Bereich, Regeln, wer verbinden
 * darf), «Mitglieder» (freischalten/sperren) und «Verbindungen» (Details, Zugriffe, Widerruf).
 * Änderungen an den Einstellungen sammelt die Speicherleiste; Einschalten und Erweitern verlangen im
 * Backend einen Step-up, den browserApiFetch selbst abfragt. Einsicht nach Entscheid 4: Bereiche,
 * Filter in Worten, Zeitpunkte und Anzahlen, keine Objekt-IDs.
 */
export function TenantClaudeSettings({
  initialSettings,
  initialUsers,
  initialUsersTotal,
  initialConnections,
}: {
  initialSettings: ClaudeTenantSettings;
  /** erste Seite (höchstens 100); Suche fragt das Backend */
  initialUsers: ClaudeTenantUser[];
  initialUsersTotal?: number;
  initialConnections: ClaudeTenantConnection[];
}) {
  const t = useTranslations("claudeAccess.tenant");
  const tAccess = useTranslations("claudeAccess");
  const locale = useLocale();
  const confirm = useConfirm();
  const showToast = useToast();
  const heroTitleId = useId();
  const heroTextId = useId();
  const [settings, setSettings] = useState(initialSettings);
  const [draft, setDraft] = useState<ClaudeTenantSettingsInput>(toInput(initialSettings));
  const [users, setUsers] = useState(initialUsers);
  const [usersTotal, setUsersTotal] = useState(initialUsersTotal ?? initialUsers.length);
  const [connections, setConnections] = useState(initialConnections);
  const [saving, setSaving] = useState(false);
  const [enableOpen, setEnableOpen] = useState(false);
  const [tab, setTab] = useState("settings");

  const saved = toInput(settings);
  const dirty = JSON.stringify(saved) !== JSON.stringify(draft);
  const widens = dirty && widensAccess(saved, draft);
  const activeConnections = connections.filter(isOpenConnection);

  const userCounts = useMemo(() => {
    const counts: Record<Effective, number> = { can_connect: 0, blocked: 0, not_allowed: 0 };
    for (const user of users) counts[effectiveUserState(user, draft.user_mode)] += 1;
    return counts;
  }, [users, draft.user_mode]);

  function update(patch: Partial<ClaudeTenantSettingsInput>) {
    setDraft((current) => ({ ...current, ...patch }));
  }

  async function setArea(area: ClaudeArea, on: boolean) {
    if (area === "photos" && on) {
      const ok = await confirm({ title: t("photosConfirm.title"), message: t("photosConfirm.message"), confirmLabel: t("photosConfirm.confirm") });
      if (!ok) return;
    }
    setDraft((current) => ({
      ...current,
      areas: { ...current.areas, [area]: on },
      // Originale hängen an Fotos
      allow_photo_originals: area === "photos" && !on ? false : current.allow_photo_originals,
    }));
  }

  async function persist(next: ClaudeTenantSettingsInput, successText: string) {
    setSaving(true);
    try {
      // Einschalten verlangt die Bestätigung des Hinweistexts (im Dialog «erlauben» gegeben)
      const result = await saveClaudeTenantSettings(!saved.enabled && next.enabled ? { ...next, acknowledged: true } : next);
      setSettings(result);
      showToast(successText, "success");
      return result;
    } catch (error) {
      showToast(apiErrorMessage(error, tAccess, "errors", t("toasts.failed")), "error");
      return null;
    } finally {
      setSaving(false);
    }
  }

  async function save() {
    const result = await persist(draft, t("toasts.saved"));
    if (result) setDraft(toInput(result));
  }

  async function toggleMain(on: boolean) {
    if (on) {
      setEnableOpen(true);
      return;
    }
    // Nur im Entwurf eingeschaltet: einfach zurücknehmen
    if (!saved.enabled) {
      update({ enabled: false });
      return;
    }
    const ok = await confirm({
      title: t("disableConfirm.title"),
      message: t("disableConfirm.message", { count: activeConnections.length }),
      tone: "danger",
      confirmLabel: t("disableConfirm.confirm"),
    });
    if (!ok) return;
    // Ausschalten gilt sofort; andere ungespeicherte Änderungen bleiben im Entwurf
    const result = await persist({ ...saved, enabled: false }, t("toasts.disabled"));
    if (result) setDraft((current) => ({ ...current, enabled: false }));
  }

  const notBooked = !settings.feature_booked;
  const platformOff = !settings.platform_enabled;
  const on = draft.enabled && !notBooked;
  const neverSetUp = !settings.enabled && !settings.acknowledged_at;
  let status: { key: "notBooked" | "platformOff" | "on" | "off"; variant: BadgeVariant };
  if (notBooked) status = { key: "notBooked", variant: "neutral" };
  else if (platformOff) status = { key: "platformOff", variant: "warning" };
  else if (settings.enabled) status = { key: "on", variant: "success" };
  else status = { key: "off", variant: "neutral" };

  const hero = (
    <section className={on ? "claude-hero claude-hero-on" : "claude-hero"} aria-labelledby={heroTitleId} data-search-anchor="claude-enable">
      <div className="claude-hero-main">
        <span className="claude-hero-icon" aria-hidden="true">
          <SparkleIcon />
        </span>
        <div className="claude-hero-text">
          <div className="claude-hero-head">
            <h2 id={heroTitleId} className="claude-hero-title">{notBooked ? t("hero.titleNotBooked") : t("hero.title")}</h2>
            <Badge variant={status.variant} dot>{t(`hero.status.${status.key}`)}</Badge>
          </div>
          <p id={heroTextId} className="claude-hero-description">
            {notBooked ? t("hero.textNotBooked") : on ? t("hero.textOn") : t("hero.textOff")}
          </p>
        </div>
        {!notBooked ? (
          <label className="switch-row claude-hero-switch">
            <input
              type="checkbox"
              role="switch"
              className="switch-input"
              checked={draft.enabled}
              disabled={saving}
              aria-labelledby={heroTitleId}
              aria-describedby={heroTextId}
              onChange={(event) => void toggleMain(event.target.checked)}
            />
            <span className="switch-track" aria-hidden="true" />
          </label>
        ) : null}
      </div>
      {on ? (
        <div className="claude-hero-facts">
          {settings.connector_url ? (
            <div className="field-stack">
              <span className="field-label">{t("access.connectorUrl")}</span>
              <CopyField label={t("access.connectorUrl")} value={settings.connector_url} />
            </div>
          ) : (
            <p className="field-help">{t("access.noConnector")}</p>
          )}
          <p className="field-help claude-hero-limits">
            {t("access.limits", {
              perMinute: formatInteger(settings.limits.calls_per_minute, locale),
              perDay: formatInteger(settings.limits.calls_per_day, locale),
              images: formatInteger(settings.limits.images_per_day, locale),
              originals: formatInteger(settings.limits.originals_per_day, locale),
            })}
          </p>
        </div>
      ) : null}
    </section>
  );

  if (notBooked) {
    return (
      <div className="section-stack claude-tenant">
        {hero}
        <div className="claude-banner-row">
          <StatusBanner tone="info" message={t("featureMissing")} />
          <Link href="/tenant-settings/abo" className="claude-banner-link">{t("aboLink")}</Link>
        </div>
        <CapabilityList />
      </div>
    );
  }

  // Feste Stufen plus der gespeicherte bzw. gewählte Wert (das Backend erlaubt 1..365)
  const expiryOptions = Array.from(new Set([...EXPIRY_STEPS, saved.max_expiry_days, draft.max_expiry_days])).sort((a, b) => a - b);
  const partialUsers = usersTotal > users.length;

  const settingsPanel = (
    <div className="claude-settings-grid">
      <section className="section-card claude-card" aria-labelledby="claude-areas-title" data-search-anchor="claude-areas">
        <div className="claude-card-head">
          <h2 id="claude-areas-title" className="claude-card-title">{t("areas.title")}</h2>
          <p className="muted">{t("areas.help")}</p>
        </div>
        <div className="claude-switch-list">
          {settings.available_areas.map((area) => (
            <div key={area} className="claude-switch-item">
              <Switch
                checked={Boolean(draft.areas[area])}
                onChange={(value) => void setArea(area, value)}
                label={tAccess(`areas.${area}`)}
                help={tAccess(`areaDescriptions.${area}`)}
              />
              {area === "photos" && draft.areas.photos ? (
                <div className="claude-switch-children">
                  <Switch
                    checked={draft.allow_photo_originals}
                    onChange={(allow_photo_originals) => update({ allow_photo_originals })}
                    label={t("areas.originals")}
                    help={t("areas.originalsHelp")}
                  />
                  <StatusBanner tone="warning" message={t("areas.photosHint")} />
                </div>
              ) : null}
              {area === "submissions" && draft.areas.submissions ? (
                <div className="claude-switch-children">
                  <StatusBanner tone="warning" message={t("areas.submissionsHint")} />
                </div>
              ) : null}
            </div>
          ))}
        </div>

        <h3 className="claude-card-subtitle">{t("rules.title")}</h3>
        <div className="field-stack">
          <span className="field-label" id="claude-expiry-label">{t("rules.maxExpiry")}</span>
          <SegmentedControl
            aria-labelledby="claude-expiry-label"
            className="claude-expiry"
            options={expiryOptions.map((days) => ({ value: String(days), label: t("rules.days", { count: days }) }))}
            value={String(draft.max_expiry_days)}
            onChange={(value) => update({ max_expiry_days: Number(value) })}
          />
          <span className="field-help">{t("rules.maxExpiryHelp")}</span>
        </div>
        <Switch
          checked={draft.force_name_masking}
          onChange={(force_name_masking) => update({ force_name_masking })}
          label={t("rules.forceMasking")}
          help={`${t("rules.forceMaskingHelp")} ${tAccess("maskingLimits")}`}
        />
      </section>

      <section className="section-card claude-card" aria-labelledby="claude-mode-title">
        <div className="claude-card-head">
          <h2 id="claude-mode-title" className="claude-card-title">{t("mode.title")}</h2>
        </div>
        <div className="claude-mode-choices" role="radiogroup" aria-labelledby="claude-mode-title">
          {(["only_listed", "all_allowed"] as const).map((mode) => (
            <label key={mode} className="field-radio-option">
              <input type="radio" name="claude-user-mode" value={mode} checked={draft.user_mode === mode} onChange={() => update({ user_mode: mode })} />
              <span className="claude-choice-text">
                <span className="claude-choice-label">
                  <strong>{t(`mode.${mode}`)}</strong>
                  {mode === "only_listed" ? <Badge variant="info">{t("mode.recommended")}</Badge> : null}
                </span>
                <span className="field-help">{t(`mode.${mode}Help`)}</span>
              </span>
            </label>
          ))}
        </div>
        <div className="claude-mode-result">
          <span className="field-label">{t("mode.resultLabel")}</span>
          <p>
            {t("mode.result", { can: userCounts.can_connect, total: users.length, blocked: userCounts.blocked })}
            {partialUsers ? ` ${t("users.partial", { shown: users.length, total: usersTotal })}` : ""}
          </p>
        </div>
      </section>
    </div>
  );

  return (
    <div className="section-stack claude-tenant">
      {hero}
      {platformOff ? <StatusBanner tone="warning" message={t("platformDisabled")} /> : null}
      {neverSetUp ? <CapabilityList /> : null}

      <Tabs
        activeId={tab}
        onChange={setTab}
        tabs={[
          { id: "settings", label: t("tabs.settings"), content: settingsPanel },
          {
            id: "users",
            label: t("tabs.users"),
            count: userCounts.can_connect,
            content: (
              <TenantUsersPanel
                users={users}
                usersTotal={usersTotal}
                mode={draft.user_mode}
                onUsers={(items, total) => {
                  setUsers(items);
                  if (total !== undefined) setUsersTotal(total);
                }}
              />
            ),
          },
          {
            id: "connections",
            label: t("tabs.connections"),
            count: activeConnections.length,
            content: (
              <TenantConnectionsPanel
                connections={connections}
                onRevoked={(updated) => {
                  setConnections((current) => current.map((item) => (item.id === updated.id ? { ...item, ...updated } : item)));
                  setUsers((current) =>
                    current.map((item) => (item.id === updated.user?.id ? { ...item, active_connection_count: Math.max(0, item.active_connection_count - 1) } : item)),
                  );
                }}
              />
            ),
          },
        ]}
      />

      {dirty ? (
        <div className="claude-save-bar" role="region" aria-label={t("saveBar.title")}>
          <span className="claude-save-bar-text">
            <strong>{t("saveBar.title")}</strong>
            <span>{widens ? t("saveBar.widens") : t("saveBar.narrows")}</span>
          </span>
          <button type="button" className="button-ghost" onClick={() => setDraft(saved)} disabled={saving}>
            {t("actions.reset")}
          </button>
          <button type="button" className="button-primary" onClick={() => void save()} disabled={saving}>
            {t("actions.save")}
          </button>
        </div>
      ) : null}

      <Modal
        open={enableOpen}
        title={t("enableDialog.title")}
        description={t("enableDialog.message")}
        onClose={() => setEnableOpen(false)}
        footer={
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={() => setEnableOpen(false)}>
              {t("enableDialog.cancel")}
            </button>
            <button
              type="button"
              className="button-primary"
              data-modal-save
              onClick={() => {
                update({ enabled: true });
                setEnableOpen(false);
              }}
            >
              {t("enableDialog.confirm")}
            </button>
          </div>
        }
      >
        <dl className="claude-facts">
          {(["recipient", "responsible", "can"] as const).map((key) => (
            <div key={key} className="claude-fact">
              <dt>{t(`enableDialog.facts.${key}`)}</dt>
              <dd>{t(`enableDialog.facts.${key}Value`)}</dd>
            </div>
          ))}
        </dl>
      </Modal>
    </div>
  );
}
