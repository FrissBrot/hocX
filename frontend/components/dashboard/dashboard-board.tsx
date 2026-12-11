"use client";

import { useMemo, useRef, useState, type ReactNode } from "react";
import type { Route } from "next";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";

import { dateParts, todayIso } from "@/components/mobile/mobile-utils";
import { SetupCard } from "@/components/setup/setup-card";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Modal } from "@/components/ui/modal";
import { ReorderButtons } from "@/components/ui/reorder-buttons";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { DASHBOARD_SIZE_COLUMNS, DASHBOARD_WIDGET_SIZES } from "@/lib/dashboard-catalog.generated";
import { useRegisterDashboardQuickActions, type QuickActionEntry } from "@/lib/dashboard/quick-actions-store";
import type { SetupState } from "@/types/api";

import { addWidget, hideWidget, moveWidget, packSpans, resizeWidget, spanClass } from "./dashboard-layout";
import type { DashboardData, DashboardFocusId, DashboardLayoutItem, DashboardQuickAction, DashboardWidgetId, DashboardWidgetSize } from "./dashboard-types";
import { useFinesEnabled } from "@/lib/fines";
import { useDashboard } from "./use-dashboard";
import { WidgetFrame } from "./widget-frame";
import { AccessWidgetBody, FilesWidgetBody, OrgWidgetBody, ReviewWidgetBody, SecurityWidgetBody, SubsWidgetBody } from "./widgets-admin";
import { CashWidgetBody, ChartWidgetBody, FinesWidgetBody, MyFinesWidgetBody, TxWidgetBody } from "./widgets-finance";
import {
  AgendaWidgetBody,
  agendaBadge,
  AttendWidgetBody,
  CountsWidgetBody,
  PackagesWidgetBody,
  ProtocolListBody,
  SessionWidgetBody,
  TodosWidgetBody,
  todosBadge,
} from "./widgets-meetings";

/** Ziel der Schnellaktionen und der Hauptaktion unten im Widget. */
const QUICK_ACTION_HREF: Record<DashboardQuickAction, string> = {
  invite: "/users",
  new_protocol: "/protocols?create=1",
  new_transaction: "/finances",
  new_fine: "/fines",
  new_todo: "/todos",
};

/** Hauptaktion unten im Widget: [Aktion im Widget, Übersetzung, Ziel] */
const WIDGET_FOOTER: Partial<Record<DashboardWidgetId, { action: string; label: string; href: string }>> = {
  drafts: { action: "create_protocol", label: "quickActions.new_protocol", href: "/protocols?create=1" },
  subs: { action: "request", label: "footer.requestSubmission", href: "/submission-assignments" },
  files: { action: "upload", label: "footer.upload", href: "/files" },
  access: { action: "invite", label: "quickActions.invite", href: "/users" },
};

type Props = {
  initialData: DashboardData | null;
  userName?: string;
  setupState?: SetupState | null;
  variant?: "desktop" | "mobile";
};

export function DashboardBoard({ initialData, userName, setupState = null, variant = "desktop" }: Props) {
  const t = useTranslations("dashboard");
  const locale = useLocale();
  const router = useRouter();
  const confirm = useConfirm();
  const showToast = useToast();
  const { data, failed, reload, saveLayout } = useDashboard(initialData);
  const [draft, setDraft] = useState<DashboardLayoutItem[] | null>(null);
  const [saving, setSaving] = useState(false);
  const cashAmountRef = useRef<HTMLInputElement>(null);
  const mobile = variant === "mobile";
  const customizing = draft !== null;
  // Bussen ein-/ausschaltbar (1.15): «+ Busse» führt ohne Bussen-System ins Leere. Widgets filtert
  // das Backend; die Schnellaktionen hier zusätzlich, sie werden nie gespeichert.
  const showsFines = useFinesEnabled();
  const quickActions = useMemo(
    () => (data?.quick_actions ?? []).filter((code) => showsFines || code !== "new_fine"),
    [data, showsFines],
  );

  const quickEntries = useMemo<QuickActionEntry[]>(
    () =>
      quickActions.map((code) => ({
        key: code,
        label: t(`quickActions.${code}`),
        onSelect: () => runQuickAction(code),
      })),
    // runQuickAction liest nur stabile Werte (Router, Ref, aktuelle Daten)
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [quickActions, t],
  );
  // Smartphone: Schnellaktionen sitzen im «+» der unteren Navigation (mobile-shell.tsx)
  useRegisterDashboardQuickActions(mobile ? quickEntries : EMPTY_ACTIONS);

  function runQuickAction(code: DashboardQuickAction) {
    if (code === "new_transaction" && cashAmountRef.current) {
      cashAmountRef.current.scrollIntoView({ block: "center", behavior: "smooth" });
      cashAmountRef.current.focus({ preventScroll: true });
      return;
    }
    router.push(QUICK_ACTION_HREF[code] as Route);
  }

  if (!data) {
    return (
      <div className="dash-page">
        <div className="dash-widget-notice" role="status">
          <p className="muted">{failed ? t("state.loadFailed") : t("loading")}</p>
          {failed ? (
            <button type="button" className="button-secondary" onClick={() => void reload()}>
              {t("state.retry")}
            </button>
          ) : null}
        </div>
      </div>
    );
  }

  const layout = draft ?? data.layout;
  // Gespeichertes Layout, nicht der Entwurf: die Karte springt beim Anpassen nicht ein und aus
  // und nur, wenn es den Stand auch zeigt (nicht «zweiter Faktor nötig» oder «Fehler»)
  const orgState = data.widgets.org?.state;
  const orgWidgetShown = data.layout.some((item) => item.id === "org") && (orgState === "normal" || orgState === "empty");
  const titleOf = (id: DashboardWidgetId) => t(`widgets.${id}.title`);
  // Beim Anpassen die gewählte Grösse zeigen, sonst Zeilen ohne Lücken
  const spans = customizing ? layout.map((item) => DASHBOARD_SIZE_COLUMNS[item.size]) : packSpans(layout.map((item) => item.size));
  const addable = data.available.filter((item) => !layout.some((entry) => entry.id === item.id));

  async function finishCustomizing() {
    if (!draft || !data) return;
    setSaving(true);
    try {
      await saveLayout(data.focus, draft);
      setDraft(null);
      showToast(t("customize.saved"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("customize.saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  async function resetLayout() {
    if (!data) return;
    const ok = await confirm({ title: t("customize.resetTitle"), message: t("customize.resetMessage"), confirmLabel: t("customize.reset") });
    if (!ok) return;
    setSaving(true);
    try {
      await saveLayout(data.focus, "reset");
      setDraft(null);
      showToast(t("customize.resetDone"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("customize.saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  async function switchFocus(focus: DashboardFocusId) {
    if (!data || focus === data.focus) return;
    try {
      await saveLayout(focus, null);
      setDraft(null);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("customize.saveFailed"), "error");
    }
  }

  function renderBody(id: DashboardWidgetId, size: DashboardWidgetSize): ReactNode {
    const widget = data!.widgets[id];
    if (!widget?.data) return null;
    switch (id) {
      case "session":
        return <SessionWidgetBody widget={widget} />;
      case "todos":
        return <TodosWidgetBody widget={widget} size={size} />;
      case "agenda":
        return <AgendaWidgetBody widget={widget} size={size} />;
      case "drafts":
      case "approve":
        return <ProtocolListBody widget={widget} id={id} />;
      case "packages":
        return <PackagesWidgetBody widget={widget} />;
      case "attend":
        return <AttendWidgetBody widget={widget} />;
      case "counts":
        return <CountsWidgetBody widget={widget} />;
      case "cash":
        return <CashWidgetBody ref={cashAmountRef} widget={widget} onChanged={() => void reload()} />;
      case "fines":
        return <FinesWidgetBody widget={widget} onChanged={() => void reload()} />;
      case "tx":
        return <TxWidgetBody widget={widget} />;
      case "chart":
        return <ChartWidgetBody widget={widget} />;
      case "myfines":
        return <MyFinesWidgetBody widget={widget} />;
      case "subs":
        return <SubsWidgetBody widget={widget} />;
      case "review":
        return <ReviewWidgetBody widget={widget} />;
      case "files":
        return <FilesWidgetBody widget={widget} />;
      case "org":
        return <OrgWidgetBody widget={widget} />;
      case "access":
        return <AccessWidgetBody widget={widget} />;
      case "security":
        return <SecurityWidgetBody widget={widget} />;
      default:
        return null;
    }
  }

  function editBar(item: DashboardLayoutItem, index: number) {
    const title = titleOf(item.id);
    const sizes = DASHBOARD_WIDGET_SIZES[item.id] ?? [];
    return (
      <div className="dash-edit-bar">
        {sizes.length > 1 ? (
          <span className="dash-size-group" role="group" aria-label={t("customize.sizeGroup", { title })}>
            {sizes.map((size) => (
              <button
                key={size}
                type="button"
                className={`dash-size${item.size === size ? " dash-size-active" : ""}`}
                aria-pressed={item.size === size}
                aria-label={t("customize.sizeAria", { size: t(`customize.size.${size}`) })}
                onClick={() => setDraft((current) => resizeWidget(current ?? layout, item.id, size))}
              >
                {size}
              </button>
            ))}
          </span>
        ) : null}
        <span className="dash-edit-actions">
          <ReorderButtons
            itemKey={`dash-${item.id}`}
            name={title}
            index={index}
            count={layout.length}
            onMove={(from, to) => setDraft((current) => moveWidget(current ?? layout, from, to - from))}
          />
          <button
            type="button"
            className="button-icon-soft"
            aria-label={t("customize.hide", { title })}
            title={t("customize.hide", { title })}
            onClick={() => setDraft((current) => hideWidget(current ?? layout, item.id))}
          >
            <span aria-hidden="true">✕</span>
          </button>
        </span>
      </div>
    );
  }

  function footerFor(id: DashboardWidgetId): ReactNode {
    const footer = WIDGET_FOOTER[id];
    const widget = data!.widgets[id];
    if (!footer || !widget?.actions.includes(footer.action)) return null;
    return (
      <button type="button" className="button-secondary" onClick={() => router.push(footer.href as Route)}>
        {t(footer.label)}
      </button>
    );
  }

  const addPanel = (
    <section className="dash-add" aria-labelledby="dash-add-title">
      <div className="dash-add-head">
        <h2 id="dash-add-title" className="dash-subtitle">
          {t("customize.addTitle")}
        </h2>
        <span className="muted">{t("customize.addHint")}</span>
      </div>
      {addable.length === 0 ? (
        <p className="muted">{t("customize.addEmpty")}</p>
      ) : (
        <ul className="dash-add-list">
          {addable.map((item) => (
            <li key={item.id} className="dash-add-item">
              <span className="dash-row-text">
                <span className="dash-row-title">{titleOf(item.id)}</span>
                <span className="dash-row-sub">{t(`widgets.${item.id}.description`)}</span>
              </span>
              <button
                type="button"
                className="button-icon-soft"
                aria-label={t("customize.add", { title: titleOf(item.id) })}
                title={t("customize.add", { title: titleOf(item.id) })}
                onClick={() => setDraft((current) => addWidget(current ?? layout, { id: item.id, size: item.default_size }))}
              >
                <span aria-hidden="true">+</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );

  const today = todayIso();
  const focusOptions = data.foci.map((focus) => ({ value: focus, label: t(`focus.${focus}`) }));

  return (
    <div className={`dash-page${mobile ? " dash-page-mobile" : ""}`} data-focus={data.focus}>
      <div className="dash-head">
        <div className="dash-head-text">
          <p className="dash-kicker">{dateParts.weekdayLongDayMonth(today, locale)}</p>
          <h1 className="page-title dash-title">{userName ? t("greeting", { name: userName }) : t("pageTitle")}</h1>
        </div>
        <div className="dash-head-actions">
          {!mobile
            ? quickActions.map((code) => (
                <button key={code} type="button" className="button-secondary" onClick={() => runQuickAction(code)}>
                  <span aria-hidden="true">+ </span>
                  {t(`quickActions.${code}`)}
                </button>
              ))
            : null}
          {mobile ? (
            <button type="button" className="button-secondary" onClick={() => setDraft(data.layout)}>
              {t("customize.button")}
            </button>
          ) : (
            <button
              type="button"
              className={customizing ? "button-primary" : "button-secondary"}
              aria-pressed={customizing}
              disabled={saving}
              onClick={() => (customizing ? void finishCustomizing() : setDraft(data.layout))}
            >
              {customizing ? t("customize.done") : t("customize.button")}
            </button>
          )}
        </div>
      </div>

      {data.foci.length > 1 ? (
        <div className="dash-focus">
          <span className="dash-focus-label" aria-hidden="true">
            {t("focusLabel")}
          </span>
          <FilterTabs options={focusOptions} value={data.focus} onChange={(value) => void switchFocus(value)} ariaLabel={t("focusLabel")} />
        </div>
      ) : null}

      {/* Einrichtungskarte (1.11) nur, solange das Widget «Organisation» nicht auf der Übersicht steht -
          das Widget zeigt den Einrichtungsstand selbst (Entscheid 1.12) */}
      {orgWidgetShown ? null : <SetupCard initialState={setupState} variant={mobile ? "mobile" : "desktop"} />}

      {customizing && !mobile ? (
        <>
          <div className="dash-customize-bar" role="status">
            <span>{t("customize.hint", { focus: t(`focus.${data.focus}`) })}</span>
            <button type="button" className="button-ghost" disabled={saving || !data.customized} onClick={() => void resetLayout()}>
              {t("customize.reset")}
            </button>
          </div>
          {addPanel}
        </>
      ) : null}

      {layout.length === 0 ? <p className="muted dash-empty-layout">{t("customize.layoutEmpty")}</p> : null}

      <div className={`dash-grid${customizing && !mobile ? " dash-grid-editing" : ""}`}>
        {layout.map((item, index) => {
          const widget = data.widgets[item.id];
          return (
            <div key={item.id} className={`dash-cell ${spanClass(spans[index])}`} data-size={item.size}>
              {widget ? (
                <WidgetFrame
                  id={item.id}
                  widget={widget}
                  badge={item.id === "todos" ? todosBadge(widget, t) : item.id === "agenda" ? agendaBadge(widget, t) : undefined}
                  edit={customizing && !mobile ? editBar(item, index) : undefined}
                  onRetry={() => void reload()}
                  footer={footerFor(item.id)}
                >
                  {renderBody(item.id, item.size)}
                </WidgetFrame>
              ) : (
                <section className="card dash-widget dash-widget-pending" aria-label={titleOf(item.id)}>
                  {customizing && !mobile ? editBar(item, index) : null}
                  <h2 className="dash-widget-title">{titleOf(item.id)}</h2>
                  <p className="muted">{t("customize.pending")}</p>
                </section>
              )}
            </div>
          );
        })}
      </div>

      {mobile ? (
        <Modal open={customizing} title={t("customize.mobileTitle")} onClose={() => setDraft(null)} size="sheet">
          <div className="dash-mobile-edit">
            <h3 className="dash-subtitle">{t("customize.onDashboard", { count: layout.length })}</h3>
            {layout.length === 0 ? <p className="muted">{t("customize.layoutEmpty")}</p> : null}
            <ul className="dash-mobile-edit-list">
              {layout.map((item, index) => (
                <li key={item.id} className="dash-mobile-edit-row">
                  <span className="dash-row-title">{titleOf(item.id)}</span>
                  <span className="dash-edit-actions">
                    <ReorderButtons
                      itemKey={`dash-m-${item.id}`}
                      name={titleOf(item.id)}
                      index={index}
                      count={layout.length}
                      onMove={(from, to) => setDraft((current) => moveWidget(current ?? layout, from, to - from))}
                    />
                    <button
                      type="button"
                      className="button-icon-soft"
                      aria-label={t("customize.hide", { title: titleOf(item.id) })}
                      onClick={() => setDraft((current) => hideWidget(current ?? layout, item.id))}
                    >
                      <span aria-hidden="true">✕</span>
                    </button>
                  </span>
                </li>
              ))}
            </ul>
            {addPanel}
            <p className="muted dash-hint">{t("customize.mobileHint")}</p>
          </div>
          <div className="modal-actions">
            <button type="button" className="button-ghost" disabled={saving || !data.customized} onClick={() => void resetLayout()}>
              {t("customize.reset")}
            </button>
            <button type="button" className="button-primary" disabled={saving} onClick={() => void finishCustomizing()}>
              {t("customize.done")}
            </button>
          </div>
        </Modal>
      ) : null}
    </div>
  );
}

const EMPTY_ACTIONS: QuickActionEntry[] = [];
