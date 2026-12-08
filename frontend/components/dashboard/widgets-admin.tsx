"use client";

import Link from "next/link";
import type { Route } from "next";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { SETUP_SETTINGS_HREF, SETUP_WIZARD_HREF } from "@/lib/setup/setup-links";
import { formatDate, formatDateTime } from "@/lib/utils/format";

import type { AccessData, DashboardWidget, FilesData, OrgData, ReviewData, SecurityData, SubsData } from "./dashboard-types";
import { WidgetEmpty } from "./widget-frame";

// ── Abgaben (offene Aufträge mit Frist) ──

export function SubsWidgetBody({ widget }: { widget: DashboardWidget }) {
  const t = useTranslations("dashboard");
  const data = widget.data as SubsData;
  if (data.items.length === 0) return <WidgetEmpty id="subs" />;
  return (
    <ul className="dash-list">
      {data.items.map((item) => {
        const percent = item.total > 0 ? Math.round((item.submitted / item.total) * 100) : 0;
        return (
          <li key={item.id} className="dash-row">
            <Link href={"/submission-assignments" as Route} className="dash-row-link">
              <span className="dash-row-text">
                <span className="dash-row-title">{item.title}</span>
                <span className="dash-row-sub">
                  {[item.deadline ? t("deadlineOn", { date: formatDate(item.deadline) }) : "", t("submittedOf", { submitted: item.submitted, total: item.total })]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              </span>
            </Link>
            <span className="dash-meter" aria-hidden="true">
              {/* Breite in % ist ein Laufzeitwert (DESIGN.md 1.5) */}
              <span className="dash-meter-fill" style={{ width: `${percent}%` }} />
            </span>
          </li>
        );
      })}
    </ul>
  );
}

// ── Abgaben prüfen ──

export function ReviewWidgetBody({ widget }: { widget: DashboardWidget }) {
  const t = useTranslations("dashboard");
  const data = widget.data as ReviewData;
  if (data.items.length === 0) return <WidgetEmpty id="review" />;
  return (
    <ul className="dash-list">
      {data.items.map((item) => (
        <li key={item.id} className="dash-row">
          <Link href={"/submission-assignments" as Route} className="dash-row-link">
            <span className="dash-row-text">
              <span className="dash-row-title">{item.title}</span>
              <span className="dash-row-sub">{t("submittedOf", { submitted: item.submitted, total: item.total })}</span>
            </span>
          </Link>
          <Badge variant="info">{t("reviewOpen")}</Badge>
        </li>
      ))}
    </ul>
  );
}

// ── Dateien ──

export function FilesWidgetBody({ widget }: { widget: DashboardWidget }) {
  const locale = useLocale();
  const data = widget.data as FilesData;
  if (data.items.length === 0) return <WidgetEmpty id="files" />;
  return (
    <ul className="dash-list">
      {data.items.map((item) => (
        <li key={item.id} className="dash-row">
          <span className="dash-file-icon" aria-hidden="true">
            {item.is_image ? "▣" : "▤"}
          </span>
          <Link href={"/files" as Route} className="dash-row-link">
            <span className="dash-row-text">
              <span className="dash-row-title">{item.original_name}</span>
              <span className="dash-row-sub">{[formatDateTime(item.created_at, locale), item.ref_label].filter(Boolean).join(" · ")}</span>
            </span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

// ── Organisation: Einrichtung, Speicher, AVV ──

export function OrgWidgetBody({ widget }: { widget: DashboardWidget }) {
  const t = useTranslations("dashboard");
  const data = widget.data as OrgData;
  const rows = [];
  if (data.setup.open) {
    rows.push(
      <li key="setup" className="dash-row">
        <span className="dash-row-text">
          <span className="dash-row-title">{t("org.setupTitle")}</span>
          <span className="dash-row-sub">{t("org.setupProgress", { done: data.setup.done, total: data.setup.total })}</span>
        </span>
        <Link href={(data.setup.mode === "wizard" ? SETUP_WIZARD_HREF : SETUP_SETTINGS_HREF) as Route} className="button-secondary dash-row-action">
          {t("org.setupContinue")}
        </Link>
      </li>,
    );
  }
  if (data.storage) {
    rows.push(
      <li key="storage" className="dash-row">
        <span className="dash-row-text">
          <span className="dash-row-title">{t("org.storageTitle")}</span>
          <span className="dash-row-sub">{t("org.storageUsed", { percent: data.storage.percent })}</span>
        </span>
        {data.storage.warning ? <Badge variant={data.storage.percent >= 95 ? "danger" : "warning"}>{t("org.storageAlmostFull")}</Badge> : null}
        <Link href={"/tenant-settings/abo" as Route} className="dash-row-inline-link">
          {t("org.storageLink")}
        </Link>
      </li>,
    );
  }
  if (data.dpa_pending) {
    rows.push(
      <li key="dpa" className="dash-row">
        <span className="dash-row-text">
          <span className="dash-row-title">{t("org.dpaTitle")}</span>
          <span className="dash-row-sub">{t("org.dpaPending")}</span>
        </span>
        <Link href={"/tenant-settings/privacy?dpa=review" as Route} className="dash-row-inline-link">
          {t("org.dpaLink")}
        </Link>
      </li>,
    );
  }
  if (!data.setup.open && !data.dpa_pending && !data.storage?.warning) {
    return (
      <>
        <WidgetEmpty id="org" />
        {data.storage ? <ul className="dash-list">{rows}</ul> : null}
      </>
    );
  }
  return <ul className="dash-list">{rows}</ul>;
}

// ── Mitglieder & Zugriff ──

export function AccessWidgetBody({ widget }: { widget: DashboardWidget }) {
  const t = useTranslations("dashboard");
  const data = widget.data as AccessData;
  if (data.logins === 0) return <WidgetEmpty id="access" />;
  return (
    <div className="dash-kpi">
      <span className="dash-kpi-value num">{data.logins}</span>
      <span className="dash-kpi-hint">{t("access.logins", { count: data.logins })}</span>
      <div className="dash-kpi-stats">
        <span>{t("access.withMfa", { count: data.with_mfa })}</span>
        {data.pending_email > 0 ? <span>{t("access.pendingEmail", { count: data.pending_email })}</span> : null}
      </div>
    </div>
  );
}

// ── Sicherheit ──

export function SecurityWidgetBody({ widget }: { widget: DashboardWidget }) {
  const t = useTranslations("dashboard");
  const data = widget.data as SecurityData;
  if (data.warnings === 0 && data.failures_24h === 0) return <WidgetEmpty id="security" />;
  return (
    <div className="dash-kpi">
      <span className="dash-kpi-value num">{data.warnings}</span>
      <span className="dash-kpi-hint">{t("security.warnings", { count: data.warnings })}</span>
      <div className="dash-kpi-stats">
        <span>{t("security.failures", { count: data.failures_24h })}</span>
        <span>{t("security.newDevices", { count: data.new_device_logins_7d })}</span>
      </div>
    </div>
  );
}
