"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ParticipantImportDialog } from "@/components/participants/participant-import-dialog";
import { HitobitoConnectDialog } from "@/components/settings/hitobito/hitobito-connect-dialog";
import { DataTable } from "@/components/ui/data-table";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { useConnectionSourceName } from "@/lib/integrations/hitobito-source";
import { finesEnabled } from "@/lib/fines-access";
import { can } from "@/lib/permissions";
import type { ParticipantBulkResult, ParticipantSummary, TenantMfaPolicy } from "@/types/api";

import { apiErrorCode } from "../setup-flow";
import { SetupActionCard, SetupChoiceList, SetupLinkCard } from "../setup-parts";
import { SetupPreview } from "../setup-preview";
import { SetupStepForm, type SetupStepProps } from "../setup-step-form";

type ProviderInfo = { key: string; enabled: boolean };

/**
 * hitobito (MiData, JublaDB, Cevi-DB) erscheint nur, wenn der Connector vorhanden und eingeschaltet
 * ist (GET /api/integrations/providers liefert «hitobito»). Ohne Recht oder bei einem Fehler: nichts.
 */
export function useHitobitoAvailable(enabled: boolean): boolean {
  const [available, setAvailable] = useState(false);
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    browserApiFetch<ProviderInfo[]>("/api/integrations/providers")
      .then((providers) => {
        if (active) setAvailable((providers ?? []).some((provider) => provider.key === "hitobito" && provider.enabled));
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [enabled]);
  return available;
}

type Way = "table" | "hand" | "later";
type HandRow = { first: string; last: string };

const EMPTY_ROW: HandRow = { first: "", last: "" };
const isFilled = (row: HandRow) => Boolean(row.first.trim() || row.last.trim());

/**
 * Immer genau eine leere Zeile mehr als ausgefüllte (am Ende). Überzählige leere Zeilen am Ende
 * fallen weg, ausser der Zeile mit dem Fokus (`keepIndex`), damit beim Tippen kein Fokus verloren geht.
 */
export function normalizeHandRows(rows: HandRow[], keepIndex = -1): HandRow[] {
  const lastFilled = rows.reduce((acc, row, i) => (isFilled(row) ? i : acc), -1);
  const length = Math.max(lastFilled + 2, keepIndex + 1);
  const next = rows.slice(0, length);
  while (next.length < lastFilled + 2) next.push({ ...EMPTY_ROW });
  return next.length === rows.length ? rows : next;
}

export function MembersStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.members");
  const connectionSourceName = useConnectionSourceName();
  const showToast = useToast();
  const [way, setWay] = useState<Way>("table");
  const [importOpen, setImportOpen] = useState(false);
  const [hitobitoOpen, setHitobitoOpen] = useState(false);
  const [imported, setImported] = useState<number | null>(null);
  const [rows, setRows] = useState<HandRow[]>([{ ...EMPTY_ROW }]);
  const hitobito = useHitobitoAvailable(can(ctx.session, "integrations.manage"));
  const existing = ctx.step.detail?.count ?? 0;

  function updateRow(index: number, patch: Partial<HandRow>) {
    // Der Fokus liegt in dieser Zeile: sie bleibt erhalten, auch wenn sie dabei leer wird.
    setRows((current) => normalizeHandRows(current.map((item, i) => (i === index ? { ...item, ...patch } : item)), index));
  }

  async function saveHand(): Promise<boolean> {
    const filled = rows.filter((row) => row.first.trim() || row.last.trim());
    for (const row of filled) {
      const first = row.first.trim();
      const last = row.last.trim();
      await browserApiFetch<ParticipantSummary>("/api/participants", {
        method: "POST",
        body: JSON.stringify({ first_name: first || null, last_name: last || null, display_name: [first, last].filter(Boolean).join(" ") }),
      });
    }
    if (filled.length) showToast(t("handSaved", { count: filled.length }), "success");
    return true;
  }

  return (
    <SetupStepForm
      ctx={ctx}
      onSubmit={async () => {
        if (way === "later") {
          await ctx.complete("skipped");
          return false;
        }
        if (way === "hand") return saveHand();
        if (imported === null && existing === 0) {
          setImportOpen(true);
          return false;
        }
        return true;
      }}
    >
      <p className="muted setup-step-intro">{t("intro")}</p>
      {existing > 0 ? <p className="setup-step-fact">{t("existing", { count: existing })}</p> : null}
      <SetupChoiceList<Way>
        legend={t("wayLabel")}
        value={way}
        onChange={setWay}
        options={[
          { value: "table", title: t("wayTable"), description: t("wayTableDesc"), meta: t("fastest") },
          { value: "hand", title: t("wayHand"), description: t("wayHandDesc") },
          { value: "later", title: t("wayLater"), description: t("wayLaterDesc") },
        ]}
      />
      {way === "table" ? (
        <div className="setup-inline-actions">
          <button type="button" className="button-secondary" onClick={() => setImportOpen(true)}>
            {t("chooseFile")}
          </button>
          {imported !== null ? <span className="setup-step-fact">{t("imported", { count: imported })}</span> : null}
        </div>
      ) : null}
      {way === "hand" ? (
        // Keine Live-Region: neue Zeilen erscheinen still am Ende, ohne Ansage. Tab vom letzten Feld
        // landet in der neuen leeren Zeile, deshalb braucht es keinen «Zeile hinzufügen»-Knopf.
        <div
          className="setup-hand-rows"
          onBlur={(event) => {
            const next = (event.relatedTarget as HTMLElement | null)?.closest?.("[data-hand-row]");
            const keep = next ? Number(next.getAttribute("data-hand-row")) : -1;
            setRows((current) => normalizeHandRows(current, keep));
          }}
        >
          {rows.map((row, index) => (
            <fieldset key={index} className="setup-hand-row" data-hand-row={index}>
              <legend className="visually-hidden">{t("rowLabel", { index: index + 1 })}</legend>
              <label className="field-stack">
                <span className="field-label">{t("firstName")}</span>
                <input value={row.first} onChange={(event) => updateRow(index, { first: event.target.value })} />
              </label>
              <label className="field-stack">
                <span className="field-label">{t("lastName")}</span>
                <input value={row.last} onChange={(event) => updateRow(index, { last: event.target.value })} />
              </label>
            </fieldset>
          ))}
        </div>
      ) : null}
      {way === "later" ? <StatusBanner tone="info" message={t("laterHint")} /> : null}
      {hitobito ? (
        // Derselbe Dialog wie unter Einstellungen › Externe Quellen (?connect=hitobito); Stile aus
        // tenant-settings.css und Texte aus «tenantSettings» lädt das Layout des Assistenten mit.
        <SetupActionCard
          title={t("hitobitoTitle")}
          description={t("hitobitoDesc")}
          label={t("hitobitoOpen")}
          onClick={() => setHitobitoOpen(true)}
        />
      ) : null}
      {hitobitoOpen ? (
        <HitobitoConnectDialog
          onClose={() => setHitobitoOpen(false)}
          onConnected={(result) => {
            showToast(t("hitobitoConnected", { count: result.created + result.linked, source: connectionSourceName(result.connection) }), "success");
            void ctx.refresh();
          }}
          onDpaRequired={() => {
            setHitobitoOpen(false);
            ctx.goTo("avv");
          }}
        />
      ) : null}
      <ParticipantImportDialog
        open={importOpen}
        onClose={() => setImportOpen(false)}
        onImported={async (result) => {
          setImportOpen(false);
          setImported(result.imported.length);
          showToast(t("imported", { count: result.imported.length }), "success");
          await ctx.refresh();
        }}
        onError={(error) => {
          if (apiErrorCode(error) !== "dpa_required") return false;
          setImportOpen(false);
          ctx.goTo("avv");
          return false;
        }}
      />
    </SetupStepForm>
  );
}

const STANDARD_ROLES = ["admin", "president", "writer", "kassier", "reader"] as const;
// Beschreibungen, die Bussen nennen: Variante ohne Bussen-System (1.15). Nur Anzeigetext, keine Rechteprüfung.
const MAY_WITHOUT_FINES: Partial<Record<(typeof STANDARD_ROLES)[number], string>> = { kassier: "kassierMayNoFines" };

export function RolesStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.roles");
  const showsFines = finesEnabled(ctx.session);
  const tNav = useTranslations("nav");
  return (
    <SetupStepForm ctx={ctx} nextLabel={t("next")}>
      <p className="muted setup-step-intro">{t("intro")}</p>
      <DataTable className="setup-roles-table" columns={[t("colRole"), t("colFor"), t("colMay")]}>
        {STANDARD_ROLES.map((role) => (
          <tr key={role}>
            <td><strong>{tNav(`roles.${role}`)}</strong></td>
            <td className="muted">{t(`${role}For`)}</td>
            <td>{t((!showsFines && MAY_WITHOUT_FINES[role]) || `${role}May`)}</td>
          </tr>
        ))}
      </DataTable>
      <SetupLinkCard title={t("open")} href="/users/roles" label={t("open")} />
    </SetupStepForm>
  );
}

export function InviteStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.invite");
  const showToast = useToast();
  const [people, setPeople] = useState<ParticipantSummary[] | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [policy, setPolicy] = useState<TenantMfaPolicy | null>(null);
  const [requireMfa, setRequireMfa] = useState(false);
  const allowed = ctx.step.permitted && !ctx.step.blocked;

  useEffect(() => {
    if (!allowed) return;
    let active = true;
    browserApiFetch<ParticipantSummary[]>("/api/participants?limit=2000")
      .then((list) => {
        if (!active) return;
        const candidates = (list ?? []).filter((person) => person.is_active && person.email && (person.login_status ?? "none") === "none");
        setPeople(candidates);
      })
      .catch(() => active && setPeople([]));
    browserApiFetch<TenantMfaPolicy>("/api/users/mfa-policy")
      .then((value) => {
        if (!active) return;
        setPolicy(value);
        setRequireMfa(value.require_mfa);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [allowed]);

  async function send(): Promise<boolean> {
    if (policy && requireMfa !== policy.require_mfa) {
      const saved = await browserApiFetch<TenantMfaPolicy>("/api/users/mfa-policy", { method: "PUT", body: JSON.stringify({ require_mfa: requireMfa }) });
      setPolicy(saved);
    }
    if (selected.length === 0) return true;
    const result = await browserApiFetch<ParticipantBulkResult>("/api/participants/bulk-invite", {
      method: "POST",
      body: JSON.stringify({ participant_ids: selected, role_id: null }),
    });
    showToast(t("sent", { count: result.done.length }), "success");
    return true;
  }

  return (
    <SetupStepForm
      ctx={ctx}
      onSubmit={send}
      nextLabel={t("send", { count: selected.length })}
      preview={ctx.mobile ? undefined : <SetupPreview kind="sidebar" tenant={ctx.tenant} step={ctx.step.key} />}
    >
      <p className="muted setup-step-intro">{t("intro")}</p>
      {people && people.length === 0 ? <StatusBanner tone="neutral" message={t("empty")} /> : null}
      {people && people.length > 0 ? <h2 className="setup-subtitle">{t("tableTitle")}</h2> : null}
      {people && people.length > 0 ? (
        <DataTable
          columns={[t("selected", { count: selected.length }), t("colPerson"), t("colEmail")]}
        >
          {people.map((person) => {
            const checked = selected.includes(person.id);
            return (
              <tr key={person.id}>
                <td>
                  <input
                    type="checkbox"
                    aria-label={t("select", { name: person.display_name })}
                    checked={checked}
                    onChange={() => setSelected(checked ? selected.filter((id) => id !== person.id) : [...selected, person.id])}
                  />
                </td>
                <td><strong>{person.display_name}</strong></td>
                <td className="muted">{person.email}</td>
              </tr>
            );
          })}
        </DataTable>
      ) : null}
      {policy ? (
        <label className="setup-toggle">
          <input type="checkbox" checked={requireMfa} onChange={(event) => setRequireMfa(event.target.checked)} />
          <span className="setup-choice-text">
            <strong>{t("mfa")}</strong>
            <span className="muted">{t("mfaHint")}</span>
          </span>
        </label>
      ) : null}
    </SetupStepForm>
  );
}
