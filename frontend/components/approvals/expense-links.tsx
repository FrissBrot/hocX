"use client";

import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { CopyField } from "@/components/ui/copy-field";
import { DataTable } from "@/components/ui/data-table";
import { LoadState } from "@/components/ui/load-state";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorCode } from "@/lib/api/error-message";
import { formatDate } from "@/lib/utils/format";
import type { ParticipantSummary } from "@/types/api";

type LinkRow = { id: string; person_name: string; created_at: string; expires_at: string; last_used_at: string | null; token: string | null; path: string };

/**
 * Persönliche Auslagen-Links (1.20 K13 FU5): die Kasse stellt einer Person einen Link aus, mit dem sie ohne Login Auslagen
 * einreicht (als sie selbst). Das Token zeigt hocX nur direkt nach dem Erstellen; danach nur Person und Ablauf. Ein neuer
 * Link einer Person widerruft ihren bisherigen. Auch unter Einstellungen › Zugangslinks sichtbar.
 */
export function ExpenseLinks() {
  const t = useTranslations("approvals.links");
  const showToast = useToast();
  const confirm = useConfirm();
  const [rows, setRows] = useState<LinkRow[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [people, setPeople] = useState<ParticipantSummary[]>([]);
  const [person, setPerson] = useState("");
  const [created, setCreated] = useState<LinkRow | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setFailed(false);
    try {
      setRows(await browserApiFetch<LinkRow[]>("/api/expenses/links"));
    } catch {
      setFailed(true);
    }
  }, []);

  useEffect(() => {
    void load();
    browserApiFetch<ParticipantSummary[]>("/api/participants?limit=500").then((list) => setPeople(list ?? [])).catch(() => setPeople([]));
  }, [load]);

  async function create() {
    setBusy(true);
    try {
      setCreated(await browserApiFetch<LinkRow>("/api/expenses/links", { method: "POST", body: JSON.stringify({ person_id: person }) }));
      setPerson("");
      await load();
    } catch (error) {
      const code = apiErrorCode(error);
      showToast(code && t.has(`errors.${code}`) ? t(`errors.${code}`) : t("errors.generic"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function revoke(row: LinkRow) {
    if (!(await confirm({ message: t("revokeConfirm", { name: row.person_name }), tone: "danger", confirmLabel: t("revoke") }))) return;
    try {
      await browserApiFetch(`/api/expenses/links/${encodeURIComponent(row.id)}`, { method: "DELETE" });
      await load();
    } catch {
      showToast(t("errors.generic"), "error");
    }
  }

  return (
    <div className="grid" data-help-id="expenses.links">
      <p className="muted">{t("intro")}</p>
      <div className="expense-links-new">
        <div className="field-stack">
          <span className="field-label" id="expense-link-person">{t("person")}</span>
          <SearchableSelect options={people} getId={(p) => p.id} getLabel={(p) => p.display_name} value={person}
            onChange={(p) => setPerson(p ? p.id : "")} triggerProps={{ "aria-labelledby": "expense-link-person" }} />
        </div>
        <button type="button" className="button-primary" disabled={!person || busy} onClick={create}>{t("create")}</button>
      </div>
      {created?.token && (
        <CopyField label={t("createdFor", { name: created.person_name })}
          value={`${window.location.origin}${created.path}#token=${encodeURIComponent(created.token)}`} />
      )}
      {rows === null ? (
        <LoadState failed={failed} onRetry={load} />
      ) : (
        <DataTable
          columns={[{ key: "person", label: t("person") }, { key: "created", label: t("created") }, { key: "expires", label: t("expires") },
            { key: "used", label: t("used") }, { key: "action", label: t("action") }]}
          emptyMessage={t("empty")}
        >
          {rows.map((row) => (
            <tr key={row.id}>
              <td>{row.person_name}</td>
              <td className="num">{formatDate(row.created_at)}</td>
              <td className="num">{formatDate(row.expires_at)}</td>
              <td className="num">{row.last_used_at ? formatDate(row.last_used_at) : "–"}</td>
              <td><button type="button" className="button-danger" onClick={() => revoke(row)}>{t("revoke")}</button></td>
            </tr>
          ))}
        </DataTable>
      )}
    </div>
  );
}
