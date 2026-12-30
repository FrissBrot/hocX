import type { ReactNode } from "react";

export type StatusBannerTone = "neutral" | "info" | "success" | "warning" | "error";

/* Icon je Ton (Strich 1.75, runde Enden wie nav-icons.tsx): der Status steht nie nur in der Farbe. */
function ToneIcon({ tone }: { tone: StatusBannerTone }) {
  return (
    <svg
      className="status-banner-icon"
      width="18"
      height="18"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {tone === "warning" ? (
        <>
          <path d="M12 3.5 2.8 19.5h18.4L12 3.5Z" />
          <path d="M12 10v4.5M12 17.2v.1" />
        </>
      ) : (
        <>
          <circle cx="12" cy="12" r="9" />
          {tone === "success" && <path d="m8 12.3 2.7 2.7L16 9.5" />}
          {tone === "error" && <path d="M12 7.5v5.5M12 16.2v.1" />}
          {tone === "info" && <path d="M12 11v5.5M12 7.8v.1" />}
          {tone === "neutral" && <path d="M8 12h8" />}
        </>
      )}
    </svg>
  );
}

/** Dauerhafter Hinweis im Inhalt in fünf Tönen, immer mit Icon und Text (design/DESIGN.md Abschnitt 4).
 *  warning und error sind `role="alert"`. Optional (1.19, Design «Hinweise in Finanz-Formularen»): `title`
 *  (was fehlt), `message` (was es bewirkt) und `action` (ein Knopf, der die Handlung nennt; auf dem
 *  Smartphone unter dem Text). */
export function StatusBanner({
  tone,
  message,
  title,
  action
}: {
  tone: StatusBannerTone;
  message: string;
  title?: string;
  action?: ReactNode;
}) {
  const role = tone === "warning" || tone === "error" ? "alert" : undefined;
  if (!title && !action) {
    return (
      <p className={`status-banner status-${tone}`} role={role}>
        <ToneIcon tone={tone} />
        <span>{message}</span>
      </p>
    );
  }
  return (
    <div className={`status-banner status-banner-rich status-${tone}`} role={role}>
      <ToneIcon tone={tone} />
      <div className="status-banner-body">
        {title ? <strong className="status-banner-title">{title}</strong> : null}
        <span>{message}</span>
      </div>
      {action ? <div className="status-banner-action">{action}</div> : null}
    </div>
  );
}
