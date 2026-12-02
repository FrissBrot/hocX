"use client";

import { useTranslations } from "next-intl";

import { ADMIN_SESSION_REJECTED_DIGEST } from "@/lib/admin-gate";

export default function GlobalError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  const t = useTranslations("common");
  // Backend erreichbar, aber Admin-Sitzungsprüfung abgelehnt (lib/api/admin-server.ts): kein Verbindungsabbruch
  const key = error?.digest === ADMIN_SESSION_REJECTED_DIGEST ? "adminSessionCheckFailed" : "connectionLost";
  return (
    <main className="login-frame">
      <section className="login-panel">
        <div className="login-brand">
          <div className="login-avatar login-avatar-fallback">
            <span>hX</span>
          </div>
          <div className="eyebrow">hocX</div>
        </div>
        <div className="login-heading">
          <h1>{t(`${key}.title`)}</h1>
          <p className="login-subtitle">{t(`${key}.description`)}</p>
        </div>
        <button type="button" className="button-secondary login-submit" onClick={() => reset()}>
          {t("retry")}
        </button>
      </section>
    </main>
  );
}
