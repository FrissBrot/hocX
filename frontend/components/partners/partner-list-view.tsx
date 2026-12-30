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
import { SearchInput } from "@/components/ui/search-input";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";

import { InvoiceSuggestionsModal } from "./invoice-suggestions-modal";
import { PartnerArchiveDialog } from "./partner-archive-dialog";
import { PartnerImportModal } from "./partner-import-modal";
import { PartnerFormModal } from "./partner-form-modal";
import { PayerOverview } from "./payer-overview";
import type { InvoiceSuggestionList, PartnerAccess, PartnerListItem, PartnerListResponse, PartnerRead, PartnerRole } from "./partner-types";
import { ListProtectedPlace, RoleBadges, SourceCell, usePartnerError } from "./partner-ui";

type RoleFilter = "all" | PartnerRole;
type View = "partners" | "payers";
const SEARCH_DELAY_MS = 250;
const PAGE_SIZE = 200;
/** «Nicht mehr zeigen» des Hinweises nach dem Update (nur Bequemlichkeit je Gerät, kein Zustand des Mandanten) */
const SUGGESTION_HINT_KEY = "hocx.partners.invoiceSuggestionHint.dismissed";
const SKELETON_ROWS = 6;

function readHintDismissed(): boolean {
  try { return window.localStorage.getItem(SUGGESTION_HINT_KEY) === "1"; } catch { return false; }
}

type Props = {
  initial: PartnerListResponse | null;
  access: PartnerAccess;
  /** Sammelansicht «Zahler» (finances.read + invoicing) */
  payersVisible: boolean;
  initialView?: View;
};

/** Seite «Geschäftspartner» (Mockup Nr. 51): Rollen-Reiter mit Anzahl, Suche, Art, Herkunft, Archivierte;
 * Tabelle (Desktop) bzw. Karten (Smartphone), Zustände leer/gefiltert leer/lädt/Fehler. Privatpersonen zeigen
 * statt des Orts «geschützt» mit Schloss. Hinweis nach dem Update auf eingetippte Empfänger (Nr. 62). */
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
  const [suggestionCount, setSuggestionCount] = useState(0);
  const first = useRef(true);

  // Hinweis nach dem Update (Nr. 62): nur wer übernehmen darf, und nur bis «Nicht mehr zeigen»
  useEffect(() => {
    if (!access.manage || !access.financeRead || readHintDismissed()) return;
    const controller = new AbortController();
    browserApiFetch<InvoiceSuggestionList>("/api/partners/invoice-suggestions", { signal: controller.signal })
      .then((result) => setSuggestionCount(result.can_adopt ? result.items.length : 0))
      .catch(() => setSuggestionCount(0));
    return () => controller.abort();
  }, [access.manage, access.financeRead]);

  function dismissHint() {
    setSuggestionCount(0);
    try { window.localStorage.setItem(SUGGESTION_HINT_KEY, "1"); } catch { /* ohne Speicher erscheint er beim nächsten Besuch wieder */ }
  }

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
    : item.has_address ? <ListProtectedPlace /> : <span className="muted">–</span>;

  const items = list?.items ?? [];
  const showOpen = access.financeRead;
  const counts = list?.role_counts ?? {};

  const roleOptions: { value: RoleFilter; label: string; count?: number }[] = (["all", "debtor", "creditor", "customer", "supplier"] as RoleFilter[])
    .map((value) => ({ value, label: t(`filter.${value}`), count: counts[value] }));

  const empty = !filtered && items.length === 0 && !failed && !loading;
  const roleLabel = role === "all" ? null : t(`filter.${role}`);
  const needle = query.trim();
  let filteredDescription = t("empty.filteredOther");
  if (roleLabel && needle) filteredDescription = t("empty.filteredRoleQuery", { filter: roleLabel, query: needle });
  else if (roleLabel) filteredDescription = t("empty.filteredRole", { filter: roleLabel });
  else if (needle) filteredDescription = t("empty.filteredQuery", { query: needle });
  const filteredEmpty = (
    <EmptyState
      title={t("empty.filteredTitle")}
      description={filteredDescription}
      actions={<button type="button" className="button-secondary" onClick={resetFilters}>{t("filter.reset")}</button>}
    />
  );
  const loadError = (
    <StatusBanner
      tone="error"
      title={t("loadError.title")}
      message={t("loadError.message")}
      actions={<button type="button" className="button-secondary" onClick={() => void load()}>{t("loadError.retry")}</button>}
      testId="partners-load-error"
    />
  );
  const firstLoad = loading && list === null;
  const anyProtected = items.some((item) => item.kind === "person" && item.has_address);
  const countLine = list ? (
    <p className="muted partners-count">
      {list.total > items.length ? t("moreHint", { shown: items.length, total: list.total }) : t("countLine", { shown: items.length, total: list.total })}
    </p>
  ) : null;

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
              <button type="button" className="button-secondary" onClick={() => setSuggestionsOpen(true)} data-help-id="partners.from_invoices">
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

      {view === "partners" && suggestionCount > 0 ? (
        <StatusBanner
          tone="info"
          title={t("updateHint.title", { count: suggestionCount })}
          message={t("updateHint.message")}
          testId="partners-update-hint"
          actions={(
            <>
              <button type="button" className="button-secondary" onClick={() => setSuggestionsOpen(true)}>{t("updateHint.view")}</button>
              <button type="button" className="button-ghost" onClick={dismissHint}>{t("updateHint.dismiss")}</button>
            </>
          )}
        />
      ) : null}

      {view === "payers" ? (
        <PayerOverview canWrite={access.financeManage} />
      ) : (
        <section className="panel">
          <div className="list-filter-row partners-filter-row partners-role-tabs">
            <FilterTabs<RoleFilter> options={roleOptions} value={role} onChange={setRole} ariaLabel={t("filter.rolesLabel")} />
          </div>
          <div className="partners-filter-row partners-filter-fields">
            <SearchInput value={query} onChange={setQuery} placeholder={t("filter.search")} clearLabel={t("filter.clearSearch")} />
            <Select className="partners-filter-select" aria-label={t("filter.kind")} value={kind} onChange={(event) => setKind(event.target.value)}>
              <option value="">{t("filter.kindAll")}</option>
              <option value="organization">{t("kind.organization")}</option>
              <option value="person">{t("kind.person")}</option>
            </Select>
            <Select className="partners-filter-select" aria-label={t("filter.source")} value={source} onChange={(event) => setSource(event.target.value)}>
              <option value="">{t("filter.sourceAll")}</option>
              <option value="manual">{t("source.manual")}</option>
              <option value="hitobito">{t("source.hitobito")}</option>
              <option value="invoice_history">{t("source.invoice_history")}</option>
            </Select>
            <Switch checked={archived} onChange={setArchived} label={t("filter.archived")} />
          </div>

          {failed ? loadError : firstLoad ? (
            <div className="partners-skeleton" aria-busy="true" aria-label={t("form.loading")}>
              {Array.from({ length: SKELETON_ROWS }, (_, index) => <Skeleton key={index} variant="block" />)}
            </div>
          ) : empty ? (
            <EmptyState
              title={t("empty.title")}
              description={t("empty.description")}
              actions={access.manage ? (
                <button type="button" className="button-secondary" onClick={() => setFormOpen(true)}>{t("actions.new")}</button>
              ) : undefined}
            />
          ) : items.length === 0 ? filteredEmpty : (
            <>
              <div className="partners-table">
                <DataTable
                  columns={[
                    t("columns.number"),
                    t("columns.name"),
                    t("columns.roles"),
                    t("columns.place"),
                    t("columns.source"),
                    ...(showOpen ? [{ key: "open", label: t("columns.openInvoices"), numeric: true }] : []),
                    t("columns.status"),
                    { key: "actions", label: t("columns.actions"), header: <span className="visually-hidden">{t("columns.actions")}</span> },
                  ]}
                  emptyMessage={filteredEmpty}
                >
                  {items.map((item) => (
                    <tr key={item.id} data-testid="partner-row" className={item.status === "archived" || item.anonymized ? "partner-row-dim" : undefined}>
                      <td className="num">{t("numberLabel", { number: String(item.number).padStart(4, "0") })}</td>
                      <td>
                        <span className="partner-name-cell">
                          <Link href={`/partners/${item.id}`} className="partner-link">{item.anonymized ? t("anonymizedName") : item.display_name}</Link>
                          <span className="partner-name-sub">
                            {t(`kind.${item.kind}`)}
                            {item.is_member ? (
                              <>
                                {" · "}
                                {access.participants && item.member_id
                                  ? <Link href={`/participants/${item.member_id}`} className="partner-link">{t("memberBadge")}</Link>
                                  : t("memberBadge")}
                              </>
                            ) : null}
                          </span>
                        </span>
                      </td>
                      <td><RoleBadges roles={item.roles} /></td>
                      <td>{place(item)}</td>
                      <td><SourceCell source={item.source} /></td>
                      {showOpen ? <td className="num num-end">{item.open_invoices ? item.open_invoices : <span className="muted">–</span>}</td> : null}
                      <td><PartnerStatus item={item} /></td>
                      <td className="table-actions"><ActionMenu items={menu(item)} ariaLabel={t("actions.menuFor", { name: item.display_name })} /></td>
                    </tr>
                  ))}
                </DataTable>
              </div>

              <ul className="partners-cards" aria-label={t("title")}>
                {items.map((item) => (
                  <li key={item.id} className={item.status === "archived" || item.anonymized ? "card partner-card partner-row-dim" : "card partner-card"}>
                    <div className="partner-card-head">
                      <span className="partner-name-cell">
                        <Link href={`/partners/${item.id}`} className="partner-link partner-card-name">{item.anonymized ? t("anonymizedName") : item.display_name}</Link>
                        <span className="partner-name-sub">{t("numberLabel", { number: String(item.number).padStart(4, "0") })} · {t(`kind.${item.kind}`)}</span>
                      </span>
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
              {anyProtected ? <p className="field-help">{t("privateNote")}</p> : null}
              {countLine}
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
  if (item.status === "archived") return <Badge variant="neutral">{t("status.archived")}</Badge>;
  return <Badge variant="success" dot>{t("status.active")}</Badge>;
}
