import type { ReactNode } from "react";

import { StatusBanner, ToneIcon, type StatusBannerTone } from "@/components/ui/status-banner";

/**
 * Hinweis der Zeit-Ansichten nach den 1.19-Mockups: wie `StatusBanner` (gleiche Töne, Icon, Rolle), zusätzlich mit
 * fetter Titelzeile und einer Aktion rechts. Ohne Titel und Aktion ist es genau der `StatusBanner`. Die Zusatzklassen
 * stehen in `app/styles/time.css`, damit das globale CSS nicht wächst.
 */
export function TimeBanner({ tone, message, title, action }: {
  tone: StatusBannerTone;
  message: string;
  title?: string;
  action?: ReactNode;
}) {
  if (!title && !action) return <StatusBanner tone={tone} message={message} />;
  return (
    <div className={`status-banner status-${tone} time-banner`} role={tone === "warning" || tone === "error" ? "alert" : undefined}>
      <ToneIcon tone={tone} />
      <span className="time-banner-body">
        {title ? <strong className="time-banner-title">{title}</strong> : null}
        {message ? <span className="time-banner-text">{message}</span> : null}
      </span>
      {action ? <span className="time-banner-action">{action}</span> : null}
    </div>
  );
}
