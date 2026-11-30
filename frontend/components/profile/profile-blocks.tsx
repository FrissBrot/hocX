import { ReactNode } from "react";

// Bausteine der Profilseite: Karte mit Titel/Beschreibung/Aktionen und Hinweis mit Ton.

type CardProps = {
  title?: string;
  description?: ReactNode;
  actions?: ReactNode;
  /** «wide» nimmt zwei Drittel der Breite, «narrow» ein Drittel, sonst die ganze Zeile */
  width?: "wide" | "narrow" | "half" | "full";
  className?: string;
  children?: ReactNode;
  headingLevel?: "h3" | "h4";
};

export function ProfileCard({ title, description, actions, width = "full", className, children, headingLevel = "h3" }: CardProps) {
  const Heading = headingLevel;
  return (
    <section className={`profile-card profile-card-${width}${className ? ` ${className}` : ""}`}>
      {title || actions ? (
        <div className="profile-card-head">
          <div className="profile-card-heading">
            {title ? <Heading className="profile-card-title">{title}</Heading> : null}
            {description ? <p className="profile-card-description">{description}</p> : null}
          </div>
          {actions ? <div className="profile-card-actions">{actions}</div> : null}
        </div>
      ) : null}
      {children}
    </section>
  );
}

export type CalloutTone = "neutral" | "info" | "warning" | "success";

export function ProfileCallout({ tone = "neutral", title, children, role, width = "full" }: { tone?: CalloutTone; title?: string; children: ReactNode; role?: "status" | "alert"; width?: "wide" | "narrow" | "half" | "full" }) {
  return (
    <div className={`profile-callout profile-callout-${tone} profile-card-${width}`} role={role}>
      {title ? <strong className="profile-callout-title">{title}</strong> : null}
      <div className="profile-callout-text">{children}</div>
    </div>
  );
}
