"use client";

import Link from "next/link";
import type { Route } from "next";
import { ReactNode, Ref } from "react";

import { MobileIcon } from "@/components/mobile/mobile-icons";
import { ProfileIcon, type ProfileIconName } from "@/components/profile/profile-icons";
import { Badge, type BadgeVariant } from "@/components/ui/badge";

// Bausteine von «Mein Profil» auf dem Smartphone (Design «hocX Profil Mobile», 2026-12-02): Kopf
// mit «‹ Zurück», gruppierte Listen mit Zeilen (Link, Knopf oder nur Anzeige) und Hinweise mit
// Symbol. Optik in app/styles/profile.css (Präfix `pm-`), Listen wie die Mobile-Gruppen der App.

/** Kopf einer Profilansicht: Zurück-Link bzw. -Knopf, darunter Titel und kurzer Satz. */
export function PmHeader({
  backLabel,
  backHref,
  onBack,
  kicker,
  title,
  text,
  actions,
  headingRef,
}: {
  backLabel?: string;
  backHref?: string;
  onBack?: () => void;
  kicker?: string;
  title: string;
  text?: string;
  actions?: ReactNode;
  headingRef?: Ref<HTMLHeadingElement>;
}) {
  const back = backLabel ? (
    <>
      <MobileIcon name="chevronLeft" size={22} strokeWidth={2.2} />
      {backLabel}
    </>
  ) : null;
  return (
    <div className="pm-header">
      {backLabel || actions ? (
        <div className="pm-header-bar">
          {backLabel && backHref ? (
            <Link href={backHref as Route} className="mobile-sheet-back pm-back">
              {back}
            </Link>
          ) : backLabel ? (
            <button type="button" className="mobile-sheet-back pm-back" onClick={onBack}>
              {back}
            </button>
          ) : (
            <span />
          )}
          {actions ? <div className="pm-header-actions">{actions}</div> : null}
        </div>
      ) : null}
      {kicker ? <span className="pm-kicker">{kicker}</span> : null}
      <h1 ref={headingRef} tabIndex={headingRef ? -1 : undefined} className="mobile-page-title pm-title">
        {title}
      </h1>
      {text ? <p className="pm-lead">{text}</p> : null}
    </div>
  );
}

/** Gruppe: Beschriftung (Grossbuchstaben), Liste in einer Karte, optional Fusstext. */
export function PmGroup({ label, badge, foot, children, className }: { label?: string; badge?: ReactNode; foot?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`pm-group${className ? ` ${className}` : ""}`} aria-label={label}>
      {label ? (
        <h2 className="pm-group-label">
          {label}
          {badge}
        </h2>
      ) : null}
      <ul className="pm-list">{children}</ul>
      {foot ? <p className="pm-foot">{foot}</p> : null}
    </section>
  );
}

export type PmRowTone = "neutral" | "accent" | "danger";

type RowContentProps = {
  icon?: ProfileIconName;
  iconTone?: PmRowTone;
  title: ReactNode;
  sub?: ReactNode;
  /** Hinweis-Punkt neben dem Titel (z. B. Mailversand fehlt), mit Text für Screenreader */
  dotLabel?: string;
  badge?: { variant: BadgeVariant; label: string } | null;
  right?: ReactNode;
  chevron?: boolean;
  danger?: boolean;
};

function RowContent({ icon, iconTone = "neutral", title, sub, dotLabel, badge, right, chevron, danger }: RowContentProps) {
  return (
    <>
      {icon ? (
        <span className={`pm-row-icon pm-row-icon-${danger ? "danger" : iconTone}`} aria-hidden="true">
          <ProfileIcon name={icon} size={17} />
        </span>
      ) : null}
      <span className="pm-row-text">
        <span className={danger ? "pm-row-title pm-row-title-danger" : "pm-row-title"}>
          {title}
          {dotLabel ? <span className="pm-row-dot" role="img" aria-label={dotLabel} /> : null}
        </span>
        {sub ? <span className="pm-row-sub">{sub}</span> : null}
      </span>
      {badge ? <Badge variant={badge.variant}>{badge.label}</Badge> : null}
      {right ? <span className="pm-row-right">{right}</span> : null}
      {chevron ? <ProfileIcon name="chevron" size={16} className="pm-row-chevron" /> : null}
    </>
  );
}

/** Zeile, die zu einer Seite führt (Link mit Pfeil). */
export function PmLinkRow({ href, external = false, ...content }: RowContentProps & { href: string; external?: boolean }) {
  return (
    <li className="pm-item">
      {external ? (
        <a href={href} className="pm-row pm-row-action" target="_blank" rel="noopener noreferrer">
          <RowContent chevron {...content} />
        </a>
      ) : (
        <Link href={href as Route} className="pm-row pm-row-action">
          <RowContent chevron {...content} />
        </Link>
      )}
    </li>
  );
}

/** Zeile mit Aktion (öffnet Dialog oder Ansicht). */
export function PmButtonRow({
  onClick,
  disabled = false,
  expanded,
  controls,
  chevron = true,
  ...content
}: RowContentProps & { onClick: () => void; disabled?: boolean; expanded?: boolean; controls?: string }) {
  return (
    <li className="pm-item">
      <button type="button" className="pm-row pm-row-action" disabled={disabled} aria-expanded={expanded} aria-controls={controls} onClick={onClick}>
        <RowContent chevron={chevron} {...content} />
      </button>
    </li>
  );
}

/** Zeile nur zur Anzeige (was die Verwaltung pflegt, Inhalt eines Exports). */
export function PmInfoRow(content: RowContentProps) {
  return (
    <li className="pm-item">
      <div className="pm-row">
        <RowContent {...content} />
      </div>
    </li>
  );
}

/** Beliebiger Inhalt als Zeile der Liste (Schalter, Formular). */
export function PmCustomRow({ children, className }: { children: ReactNode; className?: string }) {
  return <li className={`pm-item${className ? ` ${className}` : ""}`}>{children}</li>;
}

export function PmCallout({
  tone = "neutral",
  icon = "info",
  title,
  children,
  role,
}: {
  tone?: "neutral" | "info" | "success" | "warning";
  icon?: ProfileIconName;
  title?: string;
  children: ReactNode;
  role?: "status" | "note";
}) {
  return (
    <div className={`pm-callout pm-callout-${tone}`} role={role}>
      <ProfileIcon name={icon} size={18} className="pm-callout-icon" />
      <span>
        {title ? <strong>{title} </strong> : null}
        {children}
      </span>
    </div>
  );
}
