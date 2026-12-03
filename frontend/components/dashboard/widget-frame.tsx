"use client";

import Link from "next/link";
import type { Route } from "next";
import { useId, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import type { DashboardWidget, DashboardWidgetId } from "./dashboard-types";

/** Sprungziel im Kopf jedes Widgets (Fachseite). */
export const WIDGET_LINKS: Record<DashboardWidgetId, string> = {
  session: "/events",
  todos: "/todos",
  agenda: "/events",
  drafts: "/protocols",
  approve: "/protocols",
  packages: "/task-packages",
  attend: "/statistics",
  counts: "/events",
  cash: "/finances",
  fines: "/fines",
  tx: "/finances",
  chart: "/finances",
  myfines: "/fines",
  subs: "/submission-assignments",
  review: "/submission-assignments",
  files: "/files",
  org: "/tenant-settings",
  access: "/users",
  security: "/users/security",
};

/**
 * Rahmen eines Widgets: Kopf mit Titel, optionalem Badge und Sprung zur Fachseite, darunter je
 * Zustand (vom Server entschieden) Inhalt, «nur lesbar», «zweiter Faktor», leer oder Fehler.
 * Fehlt eine Aktion, fehlt einfach der Knopf - nie ein Hinweis auf Berechtigungen.
 */
export function WidgetFrame({
  id,
  widget,
  badge,
  edit,
  onRetry,
  footer,
  children,
}: {
  id: DashboardWidgetId;
  widget: DashboardWidget | undefined;
  badge?: ReactNode;
  /** Anpassen-Leiste (nur im Anpassen-Modus) */
  edit?: ReactNode;
  onRetry: () => void;
  footer?: ReactNode;
  children?: ReactNode;
}) {
  const t = useTranslations("dashboard");
  const titleId = useId();
  const state = widget?.state ?? "error";
  const title = t(`widgets.${id}.title`);

  let body: ReactNode;
  if (state === "step_up") {
    body = (
      <div className="dash-widget-notice">
        <p className="muted">{t("state.stepUp")}</p>
        <Link href={"/profile/security" as Route} className="button-secondary">
          {t("state.stepUpButton")}
        </Link>
      </div>
    );
  } else if (state === "error" || !widget?.data) {
    body = (
      <div className="dash-widget-notice" role="status">
        <p className="muted">{t("state.error")}</p>
        <button type="button" className="button-secondary" onClick={onRetry}>
          {t("state.retry")}
        </button>
      </div>
    );
  } else {
    body = (
      <>
        {children}
        {state === "read_only" ? <p className="dash-widget-note">{t("state.readOnly")}</p> : null}
      </>
    );
  }

  return (
    <section className="card dash-widget" aria-labelledby={titleId} data-widget={id} data-state={state}>
      {edit}
      <header className="dash-widget-header">
        <h2 id={titleId} className="dash-widget-title">
          {title}
        </h2>
        {badge}
        <Link href={WIDGET_LINKS[id] as Route} className="dash-widget-link">
          {t(`widgets.${id}.link`)}
          <span aria-hidden="true"> →</span>
        </Link>
      </header>
      {body}
      {footer && state !== "step_up" && state !== "error" && state !== "read_only" ? <div className="dash-widget-footer">{footer}</div> : null}
    </section>
  );
}

/** Leerer Zustand: eine Zeile, das Widget bleibt an seinem Platz. */
export function WidgetEmpty({ id }: { id: DashboardWidgetId }) {
  const t = useTranslations("dashboard");
  return <p className="muted dash-widget-empty">{t(`widgets.${id}.empty`)}</p>;
}
