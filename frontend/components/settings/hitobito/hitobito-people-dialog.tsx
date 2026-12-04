"use client";

import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
import { LoadState } from "@/components/ui/load-state";
import { useConfirm } from "@/contexts/confirm-context";
import { browserApiFetch } from "@/lib/api/client";
import { useConnectionSourceName } from "@/lib/integrations/hitobito-source";
import type { ParticipantSummary } from "@/types/api";

import type { ExternalConnection } from "../external-sources-shared";
import { useHitobitoErrorText } from "./hitobito-connect-dialog";
import type { HitobitoLinkAction, HitobitoPersonLink, HitobitoPersonLinkPage } from "./hitobito-shared";

// Verknüpfte und nicht übernommene (ignorierte) hitobito-Personen einer Verbindung (Datenhoheit
// 1.12): «Verknüpfung aufheben» bzw. «wieder verknüpfen» (mit einem bestehenden Mitglied oder beim
// nächsten Abgleich neu zuordnen/anlegen). Backend: routes/hitobito_sources.py (…/people).

const PAGE = 200;
type View = "linked" | "ignored";

export function HitobitoPeopleDialog({ connection, onClose, onChanged }: {
  connection: ExternalConnection; onClose: () => void; onChanged: (connection: ExternalConnection) => void;
}) {
  const t = useTranslations("tenantSettings.externalSources.hitobito.people");
  const tSource = useTranslations("common.hitobitoManaged");
  // Name der Datenbank dieser Verbindung (MiData, jubla.db, cevi.db bzw. Verbindungsname)
  const source = useConnectionSourceName()(connection);
  const errorText = useHitobitoErrorText(source);
  const confirm = useConfirm();
  const [view, setView] = useState<View>("linked");
  const [page, setPage] = useState<HitobitoPersonLinkPage | null>(null);
  const [members, setMembers] = useState<ParticipantSummary[] | null>(null);
  const [choice, setChoice] = useState<Record<string, string | null>>({});
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: "error" | "success"; text: string } | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const load = useCallback(async (which: View) => {
    setPage(null);
    setLoadError(null);
    try {
      setPage(await browserApiFetch<HitobitoPersonLinkPage>(`/api/integrations/hitobito/connections/${connection.id}/people?state=${which}&limit=${PAGE}`));
    } catch (caught) {
      // Ladefehler an Stelle der Liste (mit «Erneut laden»), nicht als Banner über «Wird geladen …»
      setLoadError(errorText(caught, t("loadError")));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- errorText/t sind stabil genug
  }, [connection.id]);

  useEffect(() => { void load(view); }, [load, view]);

  useEffect(() => {
    if (view !== "ignored" || members !== null) return;
    browserApiFetch<ParticipantSummary[]>("/api/participants?include_former=true&limit=1000")
      .then((list) => setMembers(list ?? []))
      .catch(() => setMembers([]));
  }, [view, members]);

  async function act(row: HitobitoPersonLink, action: HitobitoLinkAction) {
    if (busy) return;
    const name = row.person?.display_name ?? t("number", { source, id: row.external_id });
    if (action === "unlink") {
      const ok = await confirm({
        title: tSource("unlinkTitle", { source }),
        message: tSource("unlinkMessage", { source, name }),
        confirmLabel: tSource("unlinkConfirm"),
      });
      if (!ok) return;
    }
    setBusy(true);
    setMessage(null);
    try {
      const url = `/api/integrations/hitobito/connections/${connection.id}/people/${row.id}/${action === "unlink" ? "unlink" : "relink"}`;
      const body = action === "unlink" ? undefined : JSON.stringify(
        action === "link" ? { action: "link", participant_id: choice[row.id] ?? row.person?.id ?? null } : { action: "reevaluate" },
      );
      const result = await browserApiFetch<{ result: string; connection: ExternalConnection | null }>(url, { method: "POST", body });
      if (result.connection) onChanged(result.connection);
      setMessage({ tone: "success", text: t(`done.${action}`, { name }) });
      await load(view);
    } catch (caught) {
      setMessage({ tone: "error", text: errorText(caught, t("actionError")) });
    } finally {
      setBusy(false);
    }
  }

  // Nur Mitglieder ohne Verknüpfung (das bisherige Mitglied ist nach dem Aufheben wieder frei)
  const free = (members ?? []).filter((member) => !member.external_source);
  const items = page?.items ?? [];
  const more = page !== null && page.total > items.length;

  return (
    <Modal open size="wide" className="hitobito-conflicts" title={t("title", { name: connection.display_name })} description={t("description", { source })} onClose={onClose}>
      <div className="hitobito-conflicts-body section-stack">
        <SegmentedControl
          aria-label={t("viewLabel")} value={view} onChange={(value) => { setMessage(null); setView(value); }}
          options={[
            { value: "linked", label: t("viewLinked", { count: connection.people?.linked ?? 0 }) },
            { value: "ignored", label: t("viewIgnored", { count: connection.people?.ignored ?? 0 }) },
          ]}
        />
        <p className="field-help">{view === "linked" ? t("linkedHelp") : t("ignoredHelp", { source })}</p>
        {message ? <StatusBanner tone={message.tone} message={message.text} /> : null}
        {page === null ? <LoadState failed={loadError} onRetry={() => void load(view)} loadingLabel={t("loading")} /> : (
          <DataTable
            columns={[
              { key: "person", label: t("columns.person") },
              { key: "hitobito", label: t("columns.hitobito", { source }) },
              { key: "actions", label: t("columns.actions") },
            ]}
            emptyMessage={view === "linked" ? t("emptyLinked") : t("emptyIgnored")}
            className="external-sources-mini-table"
          >
            {items.map((row) => {
              const name = row.person?.display_name ?? t("number", { source, id: row.external_id });
              return (
                <tr key={row.id}>
                  <td>
                    <span className="external-sources-cell-text">
                      <strong>{row.person?.display_name ?? <span className="muted">{view === "ignored" ? t("noMember") : "–"}</span>}</strong>
                      {row.person?.has_login ? <Badge variant="info">{t("login")}</Badge> : null}
                    </span>
                  </td>
                  <td>
                    {row.url ? (
                      <a href={row.url} target="_blank" rel="noopener noreferrer">
                        {t("number", { source, id: row.external_id })}<span className="visually-hidden"> {tSource("newTab")}</span>
                      </a>
                    ) : t("number", { source, id: row.external_id })}
                  </td>
                  <td>
                    {view === "linked" ? (
                      <button type="button" className="button-ghost" disabled={busy} onClick={() => void act(row, "unlink")}
                        aria-label={t("unlinkFor", { name })}>
                        {t("unlink")}
                      </button>
                    ) : (
                      <span className="hitobito-row-actions">
                        <SearchableSelect<ParticipantSummary, string>
                          options={free}
                          getId={(member) => member.id}
                          getLabel={(member) => member.display_name}
                          value={choice[row.id] ?? row.person?.id ?? null}
                          onChange={(member) => setChoice((current) => ({ ...current, [row.id]: member?.id ?? null }))}
                          placeholder={t("chooseMember")}
                          disabled={busy || members === null}
                          triggerProps={{ "aria-label": t("chooseMemberFor", { name }) }}
                        />
                        <button type="button" className="button-secondary" disabled={busy || !(choice[row.id] ?? row.person?.id)}
                          onClick={() => void act(row, "link")}>
                          {t("relink")}
                        </button>
                        <button type="button" className="button-ghost" disabled={busy} onClick={() => void act(row, "reevaluate")}>{t("reevaluate")}</button>
                      </span>
                    )}
                  </td>
                </tr>
              );
            })}
          </DataTable>
        )}
        {more ? <p className="field-help">{t("more", { shown: items.length, total: page?.total ?? 0 })}</p> : null}
      </div>
    </Modal>
  );
}
