"use client";

import { useCallback, useEffect, useId, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Pagination } from "@/components/ui/pagination";
import { Switch } from "@/components/ui/switch";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate } from "@/lib/utils/format";

import { PrivacyCallout, PrivacyCard, PrivacyIcon } from "./privacy-shared";

export type RetentionPolicy = {
  submissions_months: number | null;
  unlinked_gallery_years: number | null;
  /** Verlauf alter Kontaktwerte (1.17): Monate, null = unbegrenzt (ab Werk) */
  contact_history_months: number | null;
  /** Löschfrist Kontaktdaten Ausgetretener (P7, 1.18): Monate nach Austritt, null = aus (ab Werk) */
  contact_exit_months: number | null;
  /** Aufbewahrung Finanzen (FX, 1.18): Pflichtfrist in Jahren, immer aktiv, nie unter 10 */
  finance_years: number;
  auto_apply: boolean;
};

export type ProposalKind = "submission_upload" | "gallery_image" | "finance_year" | "contact_exit";

export type RetentionProposal = {
  id: string;
  kind: ProposalKind;
  label: string | null;
  reference_date: string | null;
  created_at: string;
};

type DecisionResult = { applied: number; dismissed: number; failed: number; missing: number };

// finance_years ist eine Pflichtfrist (immer aktiv, >= 10), kein ein-/ausschaltbarer Regel-Eintrag.
const RULES: { key: keyof Omit<RetentionPolicy, "auto_apply" | "finance_years">; unit: "months" | "years"; max: number; initial: number }[] = [
  { key: "submissions_months", unit: "months", max: 240, initial: 12 },
  { key: "unlinked_gallery_years", unit: "years", max: 50, initial: 5 },
  // Aus = Verlauf unbegrenzt (Entscheid R5); eingeschaltet löscht der Job contact_history_purge ältere Zeilen
  { key: "contact_history_months", unit: "months", max: 600, initial: 24 },
  // Aus = Kontaktdaten Ausgetretener bleiben (ab Werk); eingeschaltet schlägt der Job die Löschung vor (P7)
  { key: "contact_exit_months", unit: "months", max: 600, initial: 24 },
];
const KINDS: ProposalKind[] = ["submission_upload", "gallery_image", "finance_year", "contact_exit"];
const PAGE_SIZE = 25;

type RuleKey = (typeof RULES)[number]["key"];
type KindFilter = "all" | ProposalKind;

/** Ganze Zahl von 1 bis max (wie das Backend, ge=1/le=max), sonst null. */
function parseRuleValue(raw: string, max: number): number | null {
  if (!/^\d+$/.test(raw.trim())) return null;
  const value = Number(raw.trim());
  return Math.min(Math.max(value, 1), max) === value ? value : null;
}

function draftsFrom(policy: RetentionPolicy): Record<RuleKey, string> {
  return {
    submissions_months: policy.submissions_months === null ? "" : String(policy.submissions_months),
    unlinked_gallery_years: policy.unlinked_gallery_years === null ? "" : String(policy.unlinked_gallery_years),
    contact_history_months: policy.contact_history_months === null || policy.contact_history_months === undefined ? "" : String(policy.contact_history_months),
    contact_exit_months: policy.contact_exit_months === null || policy.contact_exit_months === undefined ? "" : String(policy.contact_exit_months),
  };
}

function samePolicy(a: RetentionPolicy, b: RetentionPolicy): boolean {
  return a.submissions_months === b.submissions_months && a.unlinked_gallery_years === b.unlinked_gallery_years
    && (a.contact_history_months ?? null) === (b.contact_history_months ?? null)
    && (a.contact_exit_months ?? null) === (b.contact_exit_months ?? null) && a.auto_apply === b.auto_apply;
}

/** Anzahl eingeschalteter Fristen (für die Übersicht der Seite). */
export function activeRuleCount(policy: RetentionPolicy): number {
  return RULES.filter((rule) => policy[rule.key] !== null && policy[rule.key] !== undefined).length;
}
export const RULE_TOTAL = RULES.length;

// Mandanten-Einstellungen → Datenschutz › «Aufbewahrung» (Datenschutz-Audit Paket 8, Design 2026-11-30).
// Alle Regeln sind standardmässig aus. Ausgetretene sind ab dem Austritt gesperrt (keine eigene Regel).
// Backend routes/retention.py; Vorschläge berechnet der nächtliche Job oder «Jetzt prüfen».
export function RetentionSettings({ initialPolicy, initialProposals, onPolicyChange, onProposalsChange }: {
  initialPolicy: RetentionPolicy;
  /** Vom Server mitgeliefert; ohne lädt die Karte die Vorschläge selbst. */
  initialProposals?: RetentionProposal[] | null;
  onPolicyChange?: (policy: RetentionPolicy) => void;
  onProposalsChange?: (proposals: RetentionProposal[]) => void;
}) {
  const t = useTranslations("tenantSettings.retention");
  const toast = useToast();
  const confirm = useConfirm();
  const baseId = useId();
  const [saved, setSaved] = useState(initialPolicy);
  const [policy, setPolicy] = useState(initialPolicy);
  // Eingabe als Text: ein geleertes Feld bleibt leer (statt sofort 1), sonst wird aus «24» beim Tippen «124»
  const [drafts, setDrafts] = useState(() => draftsFrom(initialPolicy));
  const draftsValid = RULES.every((rule) => (policy[rule.key] ?? null) === null || parseRuleValue(drafts[rule.key], rule.max) !== null);
  const dirty = !samePolicy(policy, saved) || RULES.some((rule) => (policy[rule.key] ?? null) !== null && drafts[rule.key] !== String(policy[rule.key]));
  const [proposals, setProposalsState] = useState<RetentionProposal[]>(initialProposals ?? []);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState<KindFilter>("all");
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);

  const setProposals = useCallback((next: RetentionProposal[]) => {
    setProposalsState(next);
    onProposalsChange?.(next);
  }, [onProposalsChange]);

  const load = useCallback(async () => {
    try {
      setProposals((await browserApiFetch<RetentionProposal[]>("/api/retention/proposals")) ?? []);
    } catch (error) {
      toast(error instanceof Error ? error.message : t("loadFailed"), "error");
    }
  }, [setProposals, t, toast]);

  const hasInitial = initialProposals !== undefined && initialProposals !== null;
  useEffect(() => {
    if (!hasInitial) void load();
  }, [hasInitial, load]);

  const counts = useMemo(() => ({
    all: proposals.length,
    submission_upload: proposals.filter((item) => item.kind === "submission_upload").length,
    gallery_image: proposals.filter((item) => item.kind === "gallery_image").length,
    finance_year: proposals.filter((item) => item.kind === "finance_year").length,
    contact_exit: proposals.filter((item) => item.kind === "contact_exit").length,
  }), [proposals]);
  const shown = filter === "all" ? proposals : proposals.filter((item) => item.kind === filter);
  const page = shown.slice(offset, offset + PAGE_SIZE);
  const paginated = shown.length > PAGE_SIZE;
  const allShownSelected = shown.length > 0 && shown.every((item) => selected.has(item.id));

  async function save() {
    if (!draftsValid) return;
    setBusy(true);
    try {
      const next = await browserApiFetch<RetentionPolicy>("/api/retention/policy", { method: "PUT", body: JSON.stringify(policy) });
      setSaved(next);
      setPolicy(next);
      setDrafts(draftsFrom(next));
      onPolicyChange?.(next);
      toast(t("saved"), "success");
    } catch (error) {
      toast(error instanceof Error ? error.message : t("saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function refresh() {
    setBusy(true);
    try {
      const next = await browserApiFetch<RetentionProposal[]>("/api/retention/proposals/refresh", { method: "POST" });
      setProposals(next);
      setSelected(new Set());
      setOffset(0);
      toast(next.length ? t("refreshed", { count: next.length }) : t("refreshedNone"), "success");
    } catch (error) {
      toast(error instanceof Error ? error.message : t("loadFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function decide(action: "apply" | "dismiss") {
    const ids = Array.from(selected);
    if (!ids.length) return;
    const chosen = proposals.filter((item) => selected.has(item.id));
    const submissions = chosen.filter((item) => item.kind === "submission_upload").length;
    const contactExit = chosen.filter((item) => item.kind === "contact_exit").length;
    const finance = chosen.filter((item) => item.kind === "finance_year").length;
    const gallery = chosen.filter((item) => item.kind === "gallery_image").length;
    const ok = action === "apply"
      ? await confirm({
        title: t("applyTitle", { count: ids.length }),
        message: [
          submissions ? t("applySubmissions", { count: submissions }) : null,
          gallery ? t("applyGallery", { count: gallery }) : null,
          contactExit ? t("applyContactExit", { count: contactExit }) : null,
          finance ? t("applyFinance", { count: finance }) : null,
          t("applyIrreversible"),
        ].filter(Boolean).join(" "),
        tone: "danger",
        confirmLabel: t("applyConfirmLabel"),
      })
      : await confirm({ title: t("dismissTitle", { count: ids.length }), message: t("dismissConfirm"), confirmLabel: t("dismiss") });
    if (!ok) return;
    setBusy(true);
    try {
      const result = await browserApiFetch<DecisionResult>("/api/retention/proposals/decide", { method: "POST", body: JSON.stringify({ ids, action }) });
      toast(t("decided", { done: result.applied + result.dismissed, failed: result.failed }), result.failed ? "error" : "success");
      setSelected(new Set());
      setOffset(0);
      await load();
    } catch (error) {
      toast(error instanceof Error ? error.message : t("saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  function toggle(id: string, checked: boolean) {
    setSelected((current) => {
      const next = new Set(current);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  function toggleAllShown() {
    setSelected(allShownSelected ? new Set() : new Set(shown.map((item) => item.id)));
  }

  return (
    <div className="privacy-stack">
      <div className="privacy-split">
        <PrivacyCard id="retention-rules" title={t("rulesTitle")} className="privacy-split-main">
          {RULES.map((rule) => {
            const value = policy[rule.key] ?? null;
            const invalid = value !== null && parseRuleValue(drafts[rule.key], rule.max) === null;
            return (
              <div key={rule.key} className="privacy-rule">
                <Switch
                  checked={value !== null}
                  label={t(`rules.${rule.key}.label`)}
                  help={t(`rules.${rule.key}.hint`)}
                  onChange={(checked) => {
                    const next = checked ? rule.initial : null;
                    setPolicy((current) => ({ ...current, [rule.key]: next }));
                    setDrafts((current) => ({ ...current, [rule.key]: next === null ? "" : String(next) }));
                  }}
                />
                {value !== null ? (
                  <div className="field-stack privacy-rule-value">
                    <label className="field-label" htmlFor={`${baseId}-${rule.key}`}>{t(`unit.${rule.unit}`)}</label>
                    <span className="privacy-rule-input">
                      <input
                        id={`${baseId}-${rule.key}`}
                        type="number"
                        min={1}
                        max={rule.max}
                        step={1}
                        value={drafts[rule.key]}
                        aria-invalid={invalid || undefined}
                        aria-describedby={`${baseId}-${rule.key}-suffix ${baseId}-${rule.key}-hint${invalid ? ` ${baseId}-${rule.key}-error` : ""}`}
                        onChange={(event) => {
                          const raw = event.target.value;
                          setDrafts((current) => ({ ...current, [rule.key]: raw }));
                          const parsed = parseRuleValue(raw, rule.max);
                          if (parsed !== null) setPolicy((current) => ({ ...current, [rule.key]: parsed }));
                        }}
                      />
                      <span className="muted" id={`${baseId}-${rule.key}-suffix`}>{t(`suffix.${rule.key}`)}</span>
                    </span>
                    <span className="field-help" id={`${baseId}-${rule.key}-hint`}>{t("rangeHint", { max: rule.max, initial: rule.initial })}</span>
                    {invalid ? <span className="field-help" id={`${baseId}-${rule.key}-error`}>{t("valueRange", { max: rule.max })}</span> : null}
                  </div>
                ) : null}
              </div>
            );
          })}
          <div className="privacy-rule privacy-rule-last">
            <Switch
              checked={policy.auto_apply}
              label={t("autoApplySubmissions")}
              help={t("autoApplyHint")}
              onChange={(checked) => setPolicy((current) => ({ ...current, auto_apply: checked }))}
            />
          </div>
          <div className="table-actions table-actions-start">
            <button type="button" className="button-primary" disabled={busy || !draftsValid || !dirty} onClick={() => void save()}>
              {t("save")}
            </button>
          </div>
        </PrivacyCard>
        <PrivacyCallout tone="info" title={t("formerTitle")} className="privacy-split-side">
          {t("formerText")}
        </PrivacyCallout>
      </div>

      <PrivacyCard
        id="retention-proposals"
        title={t("proposalsTitle")}
        count={proposals.length}
        description={t("proposalsHint")}
        actions={
          <button type="button" className="button-secondary" disabled={busy} onClick={() => void refresh()}>
            <PrivacyIcon name="refresh" />
            {t("refresh")}
          </button>
        }
      >
        {proposals.length ? (
          <div className="privacy-toolbar">
            <FilterTabs<KindFilter>
              variant="chips"
              value={filter}
              onChange={(value) => {
                setFilter(value);
                setSelected(new Set());
                setOffset(0);
              }}
              options={[
                { value: "all", label: t("filter.all"), count: counts.all },
                ...KINDS.map((kind) => ({ value: kind, label: t(`filter.${kind}`), count: counts[kind] })),
              ]}
            />
            {selected.size ? (
              <div className="privacy-bulk" role="group" aria-label={t("selectionLabel")}>
                <span className="privacy-bulk-count" aria-live="polite">{t("selectedCount", { count: selected.size })}</span>
                <button type="button" className="button-secondary" disabled={busy} onClick={() => void decide("dismiss")}>
                  {t("dismiss")}
                </button>
                <button type="button" className="button-danger" disabled={busy} onClick={() => void decide("apply")}>
                  {t("apply")}
                </button>
              </div>
            ) : null}
          </div>
        ) : null}
        <DataTable
          className="privacy-proposals"
          columns={[
            { key: "select", label: t("columns.select"), header: <span className="visually-hidden">{t("columns.select")}</span> },
            t("columns.entry"),
            t("columns.kind"),
            { key: "referenceDate", label: t("columns.referenceDate") },
          ]}
          emptyMessage={t("empty")}
        >
          {page.map((item) => {
            const label = item.label || t("unnamed");
            return (
              <tr key={item.id}>
                <td className="privacy-check-cell">
                  <input
                    type="checkbox"
                    checked={selected.has(item.id)}
                    aria-label={t("selectItem", { label })}
                    onChange={(event) => toggle(item.id, event.target.checked)}
                  />
                </td>
                <td>{label}</td>
                <td><Badge variant={item.kind === "submission_upload" || item.kind === "contact_exit" ? "warning" : item.kind === "finance_year" ? "info" : "neutral"}>{t(`kindLabel.${item.kind}`)}</Badge></td>
                <td className="muted num">{item.reference_date ? formatDate(item.reference_date) : "–"}</td>
              </tr>
            );
          })}
        </DataTable>
        {shown.length ? (
          <div className="privacy-table-foot">
            <button type="button" className="button-ghost" disabled={busy} onClick={toggleAllShown}>
              {allShownSelected ? t("selectNone") : t("selectAllCount", { count: shown.length })}
            </button>
            {paginated ? <Pagination offset={offset} limit={PAGE_SIZE} total={shown.length} onOffsetChange={setOffset} /> : null}
          </div>
        ) : null}
      </PrivacyCard>
    </div>
  );
}
