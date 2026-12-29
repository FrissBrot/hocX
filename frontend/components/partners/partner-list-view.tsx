"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { LoadState } from "@/components/ui/load-state";
import { SearchInput } from "@/components/ui/search-input";
import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";

import { InvoiceSuggestionsModal } from "./invoice-suggestions-modal";
import { PartnerArchiveDialog } from "./partner-archive-dialog";
import { PartnerImportModal } from "./partner-import-modal";
import { PartnerFormModal } from "./partner-form-modal";
import { PayerOverview } from "./payer-overview";
import type { PartnerAccess, PartnerListItem, PartnerListResponse, PartnerRead, PartnerRole } from "./partner-types";
import { KindIcon, ProtectedAddress, RoleBadges, SourceBadge, usePartnerError } from "./partner-ui";

type RoleFilter = "all" | PartnerRole;
type View = "partners" | "payers";
const SEARCH_DELAY_MS = 250;
const PAGE_SIZE = 200;

type Props = {
  initial: PartnerListResponse | null;
  access: PartnerAccess;
  /** Sammelansicht «Zahler» (finances.read + invoicing) */
  payersVisible: boolean;
  initialView?: View;
};

/** Seite «Geschäftspartner» (Brief Nr. 51): Rollen-Filter, Art, Herkunft, Archivierte, Suche; Tabelle
 * (Desktop) bzw. Karten (Smartphone). Privatpersonen zeigen statt des Orts «Adresse vorhanden». */
export function PartnerListView({ initial, access, payersVisible, initialView = "partners" }: Props) {
  const t = useTranslations("partners");
  const router = useRouter();
  const errorText = usePartnerError();
  const showToast = useToast();
  const [view, setView] = useState<View>(payersVisible ? initialView : "partners");
  const [role, setRole] = useState<RoleFilter>("all");
  const [kind, setKind] = useState("");
  const [source, setSource] = useState("");
  const [archived, setArchived] = useState(false);
  const [query, setQuery] = useState("");
  const [list, setList] = useState<PartnerListResponse | null>(initial);
  const [failed, setFailed] = useState(initial === null);
  const [loading, setLoading] = useState(false);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<PartnerRead | null>(null);
  const [archiving, setArchiving] = useState<PartnerListItem | null>(null);
  const [suggestionsOpen, setSuggestionsOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const first = useRef(true);

  const load = useCallback(async (signal?: AbortSignal) => {
    const params = new URLSearchParams({ limit: String(PAGE_SIZE), status: archived ? "all" : "active" });
    if (role !== "all") params.set("role", role);
    if (kind) params.set("kind", kind);
    if (source) params.set("source", source);
    if (query.trim()) params.set("q", query.trim());
    setLoading(true);
    try {
      setList(await browserApiFetch<PartnerListResponse>(`/api/partners?${params.toString()}`, { signal }));
      setFailed(false);
    } catch {
      if (!signal?.aborted) setFailed(true);
    } finally {
      setLoading(false);
    }
  }, [archived, role, kind, source, query]);

  useEffect(() => {
    if (first.current) { first.current = false; if (initial !== null) return; }
    const controller = new AbortController();
    const timer = window.setTimeout(() => void load(controller.signal), SEARCH_DELAY_MS);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [load, initial]);

  const filtered = role !== "all" || kind !== "" || source !== "" || archived || query.trim() !== "";
  function resetFilters() {
    setRole("all"); setKind(""); setSource(""); setArchived(false); setQuery("");
  }

  async function openEdit(item: PartnerListItem) {
    try {
      setEditing(await browserApiFetch<PartnerRead>(`/api/partners/${encodeURIComponent(item.id)}`));
    } catch (err) {
      showToast(errorText(err), "error");
    }
  }

  async function restore(item: PartnerListItem) {
    try {
      await browserApiFetch(`/api/partners/${encodeURIComponent(item.id)}/restore`, { method: "POST" });
      showToast(t("archive.restored"), "success");
      void load();
    } catch (err) {
      showToast(errorText(err), "error");
    }
  }

  function menu(item: PartnerListItem) {
    return [
      { label: t("actions.open"), onClick: () => router.push(`/partners/${item.id}`) },
      ...(access.manage && !item.anonymized ? [{ label: t("actions.edit"), onClick: () => void openEdit(item) }] : []),
      ...(access.manage && !item.anonymized
        ? item.status === "archived"
          ? [{ label: t("actions.restore"), onClick: () => void restore(item) }]
          : [{ label: t("actions.archive"), onClick: () => setArchiving(item) }]
        : []),
    ];
  }

  const place = (item: PartnerListItem) => item.kind === "organization"
    ? (item.town ?? <span className="muted">–</span>)
    : item.has_address ? <ProtectedAddress /> : <span className="muted">–</span>;

  const items = list?.items ?? [];
  const showOpen = access.financeRead;

  const roleOptions = [
    { value: "all" as RoleFilter, label: t("filter.all") },
    { value: "debtor" as RoleFilter, label: t("filter.debtor") },
    { value: "creditor" as RoleFilter, label: t("filter.creditor") },
    { value: "customer" as RoleFilter, label: t("filter.customer") },
    { value: "supplier" as RoleFilter, label: t("filter.supplier") },
  ];

  const empty = !filtered && items.length === 0 && !failed && !loading;
  const filteredEmpty = (
    <span>{t("empty.filtered")} <button type="button" className="button-ghost" onClick={resetFilters}>{t("filter.reset")}</button></span>
  );
  let tableEmpty: React.ReactNode = filteredEmpty;
  if (failed) tableEmpty = <LoadState failed onRetry={() => void load()} />;
  else if (loading) tableEmpty = <LoadState failed={false} onRetry={() => void load()} />;
  const moreHint = list && list.total > items.length
    ? <p className="muted">{t("moreHint", { shown: items.length, total: list.total })}</p>
    : null;

  return (
    <div className="grid partners-page">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("title")}</h1>
          <p className="muted">{t("lead")}</p>
        </div>
        {access.manage && view === "partners" ? (
          <div className="partners-header-actions">
            {access.financeRead ? (
              <button type="button" className="button-secondary button-ghost" onClick={() => setSuggestionsOpen(true)} data-help-id="partners.from_invoices">
                {t("actions.fromInvoices")}
              </button>
            ) : null}
            <button type="button" className="button-secondary button-ghost" onClick={() => setImportOpen(true)} data-help-id="partners.import">
              {t("actions.import")}
            </button>
            <button type="button" className="button-primary partners-new" onClick={() => setFormOpen(true)} data-help-id="partners.new">
              {t("actions.new")}
            </button>
          </div>
        ) : null}
      </div>

      {payersVisible ? (
        <FilterTabs<View>
          options={[{ value: "partners", label: t("view.partners") }, { value: "payers", label: t("view.payers") }]}
          value={view}
          onChange={setView}
          ariaLabel={t("view.label")}
        />
      ) : null}

      {view === "payers" ? (
        <PayerOverview canWrite={access.financeManage} />
      ) : (
        <section className="panel">
          <div className="list-filter-row partners-filter-row">
            <FilterTabs<RoleFilter> options={roleOptions} value={role} onChange={setRole} variant="chips" ariaLabel={t("filter.rolesLabel")} />
          </div>
          <div className="partners-filter-row partners-filter-fields">
            <SearchInput value={query} onChange={setQuery} placeholder={t("filter.search")} clearLabel={t("filter.clearSearch")} />
            <label className="field-stack partners-filter-select">
              <span className="field-label">{t("filter.kind")}</span>
              <Select value={kind} onChange={(event) => setKind(event.target.value)}>
                <option value="">{t("filter.kindAll")}</option>
                <option value="organization">{t("kind.organization")}</option>
                <option value="person">{t("kind.person")}</option>
              </Select>
            </label>
            <label className="field-stack partners-filter-select">
              <span className="field-label">{t("filter.source")}</span>
              <Select value={source} onChange={(event) => setSource(event.target.value)}>
                <option value="">{t("filter.sourceAll")}</option>
                <option value="manual">{t("source.manual")}</option>
                <option value="hitobito">{t("source.hitobito")}</option>
                <option value="invoice_history">{t("source.invoice_history")}</option>
              </Select>
            </label>
            <Switch checked={archived} onChange={setArchived} label={t("filter.archived")} />
          </div>

          {empty ? (
            <EmptyState
              title={t("empty.title")}
              description={t("empty.description")}
              actions={access.manage ? (
                <button type="button" className="button-secondary" onClick={() => setFormOpen(true)}>{t("actions.new")}</button>
              ) : undefined}
            />
          ) : (
            <>
              <div className="partners-table">
                <DataTable
                  columns={[
                    { key: "number", label: t("columns.number"), numeric: true },
                    t("columns.name"),
                    t("columns.roles"),
                    t("columns.place"),
                    t("columns.source"),
                    ...(showOpen ? [{ key: "open", label: t("columns.openInvoices"), numeric: true }] : []),
                    t("columns.status"),
                    { key: "actions", label: t("columns.actions"), header: <span className="visually-hidden">{t("columns.actions")}</span> },
                  ]}
                  emptyMessage={tableEmpty}
                >
                  {items.map((item) => (
                    <tr key={item.id} data-testid="partner-row">
                      <td className="num num-end">{t("numberLabel", { number: String(item.number).padStart(4, "0") })}</td>
                      <td>
                        <span className="partner-name-cell">
                          <KindIcon kind={item.kind} />
                          <Link href={`/partners/${item.id}`} className="partner-link">{item.anonymized ? t("anonymizedName") : item.display_name}</Link>
                          {item.is_member ? (
                            access.participants && item.member_id
                              ? <Link href={`/participants/${item.member_id}`} className="partner-member-link"><Badge variant="neutral">{t("memberBadge")}</Badge></Link>
                              : <Badge variant="neutral">{t("memberBadge")}</Badge>
                          ) : null}
                        </span>
                      </td>
                      <td><RoleBadges roles={item.roles} /></td>
                      <td>{place(item)}</td>
                      <td><SourceBadge source={item.source} /></td>
                      {showOpen ? <td className="num num-end">{item.open_invoices ?? 0}</td> : null}
                      <td><PartnerStatus item={item} /></td>
                      <td className="table-actions"><ActionMenu items={menu(item)} ariaLabel={t("actions.menuFor", { name: item.display_name })} /></td>
                    </tr>
                  ))}
                </DataTable>
              </div>

              <ul className="partners-cards" aria-label={t("title")}>
                {failed ? <li><LoadState failed onRetry={() => void load()} /></li> : null}
                {!failed && items.length === 0 ? (
                  <li className="muted">{t("empty.filtered")} <button type="button" className="button-ghost" onClick={resetFilters}>{t("filter.reset")}</button></li>
                ) : null}
                {items.map((item) => (
                  <li key={item.id} className="card partner-card">
                    <div className="partner-card-head">
                      <KindIcon kind={item.kind} />
                      <Link href={`/partners/${item.id}`} className="partner-link partner-card-name">{item.anonymized ? t("anonymizedName") : item.display_name}</Link>
                      <ActionMenu items={menu(item)} ariaLabel={t("actions.menuFor", { name: item.display_name })} />
                    </div>
                    <RoleBadges roles={item.roles} />
                    <div className="partner-card-meta">
                      <span>{place(item)}</span>
                      {item.status === "archived" ? <PartnerStatus item={item} /> : null}
                      {showOpen && item.open_invoices ? <span>{t("openInvoicesShort", { count: item.open_invoices })}</span> : null}
                    </div>
                  </li>
                ))}
              </ul>
              {moreHint}
            </>
          )}
        </section>
      )}

      {access.manage && view === "partners" ? (
        <button type="button" className="button-primary partners-fab" onClick={() => setFormOpen(true)}>{t("actions.new")}</button>
      ) : null}

      <PartnerFormModal
        open={formOpen || editing !== null}
        partner={editing}
        contactDetails={access.contactDetails}
        allowMember={access.participants}
        onClose={() => { setFormOpen(false); setEditing(null); }}
        onSaved={(saved) => {
          const created = !editing;
          setFormOpen(false);
          setEditing(null);
          if (created) router.push(`/partners/${saved.id}`);
          else void load();
        }}
      />
      {suggestionsOpen ? (
        <InvoiceSuggestionsModal onClose={() => setSuggestionsOpen(false)} onAdopted={() => { setSuggestionsOpen(false); void load(); }} />
      ) : null}
      {importOpen ? (
        <PartnerImportModal onClose={() => { setImportOpen(false); void load(); }} onDone={() => { setImportOpen(false); void load(); }} />
      ) : null}
      {archiving ? (
        <PartnerArchiveDialog
          partnerId={archiving.id}
          name={archiving.display_name}
          onClose={() => setArchiving(null)}
          onArchived={() => { setArchiving(null); void load(); }}
        />
      ) : null}
    </div>
  );
}

function PartnerStatus({ item }: { item: Pick<PartnerListItem, "status" | "anonymized"> }) {
  const t = useTranslations("partners");
  if (item.anonymized) return <Badge variant="neutral">{t("status.anonymized")}</Badge>;
  if (item.status === "archived") return <Badge variant="warning">{t("status.archived")}</Badge>;
  return <Badge variant="success" dot>{t("status.active")}</Badge>;
}
