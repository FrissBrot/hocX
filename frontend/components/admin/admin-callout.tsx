import type { ReactNode } from "react";

export type AdminCalloutTone = "neutral" | "info" | "warning" | "danger";

/** Hinweis mit optionalem Titel und Aktionen (Admin-Design «callout»): Fläche und Text aus den
 * Status-Tokens, ein Symbol nur zusätzlich zum Text. Für Fehlermeldungen nach einer Aktion bleibt
 * es bei `useToast`/`StatusBanner`; das hier ist ein dauerhafter Zustand der Seite. */
export function AdminCallout({
  tone = "neutral",
  title,
  children,
  actions,
  className,
}: {
  tone?: AdminCalloutTone;
  title?: string;
  children?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <div className={`admin-callout admin-callout-${tone}${className ? ` ${className}` : ""}`}>
      <svg className="admin-callout-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9} strokeLinecap="round" strokeLinejoin="round" width={18} height={18} aria-hidden="true">
        {tone === "warning" || tone === "danger" ? (
          <path d="M12 4 2.5 20h19L12 4zM12 10v4.5M12 17.2v.1" />
        ) : (
          <path d="M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 11v5.5M12 7.8v.1" />
        )}
      </svg>
      <div className="admin-callout-body">
        {title ? <strong className="admin-callout-title">{title}</strong> : null}
        {children ? <div className="admin-callout-text">{children}</div> : null}
        {actions ? <div className="admin-callout-actions">{actions}</div> : null}
      </div>
    </div>
  );
}
