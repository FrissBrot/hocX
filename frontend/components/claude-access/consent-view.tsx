"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { AreaList, ConfigSummaryList } from "@/components/claude-access/shared";
import { StatusBanner } from "@/components/ui/status-banner";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { connectionsHref } from "@/lib/calendar-feeds";
import { apiErrorCode } from "@/lib/api/error-message";
import { approveClaudeConsent, denyClaudeConsent, inspectClaudeConsent } from "@/lib/claude-access/api";
import { isSafeConsentRedirect } from "@/lib/claude-access/config";
import { consentRequestFromHash, rememberConsentReturn } from "@/lib/claude-access/consent-return";
import { navigateTo, postConsentCompletion } from "@/lib/claude-access/navigate";
import type { ClaudeConsentRequest } from "@/lib/claude-access/types";
import { formatTimestampDate } from "@/lib/utils/format";
import type { SessionInfo } from "@/types/api";

type LoadState = { kind: "loading" } | { kind: "failed"; code: string } | { kind: "ready"; request: ClaudeConsentRequest };
type Decision = "approve" | "deny";

/** Anfrage-ID einmal aus dem Fragment lesen (StrictMode führt Effekte doppelt aus). */
function readRequestId(): string | null {
  return consentRequestFromHash(window.location.hash);
}

/**
 * Zustimmung im OAuth-Ablauf (Plan Abschnitt 1.4 und 6, API-Vertrag Abschnitt 3): zeigt Verein,
 * Client, Ziel der Weiterleitung (MCP-Spezifikation), Verbindung, Bereiche und Filter in Worten.
 * Zustimmen geht nur für eine Verbindung, die die Person selbst vorbereitet hat. Der Rücksprung ist
 * ein Formular-POST mit `complete_token` an den Connector, nur auf https und genau `connector_host`.
 * Ohne Sitzung: Anfrage merken, Login, Rücksprung.
 */
export function ClaudeConsentView() {
  const t = useTranslations("claudeAccess.consent");
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [requestId, setRequestId] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState<Decision | null>(null);
  const [error, setError] = useState<string | null>(null);
  const headingRef = useRef<HTMLHeadingElement | null>(null);
  const idRef = useRef<string | null | undefined>(undefined);

  useEffect(() => {
    let cancelled = false;
    if (idRef.current === undefined) idRef.current = readRequestId();
    const id = idRef.current;
    if (!id) {
      setState({ kind: "failed", code: "invalid_request" });
      return;
    }
    setRequestId(id);
    (async () => {
      try {
        const session = await browserApiFetch<SessionInfo>("/api/auth/session").catch((failure: unknown) => {
          // 401 heisst «nicht angemeldet», alles andere ist ein echter Fehler
          if (failure instanceof ApiError && failure.status === 401) return null;
          throw failure;
        });
        if (cancelled) return;
        if (!session?.authenticated) {
          rememberConsentReturn(id);
          navigateTo("/login");
          return;
        }
        const request = await inspectClaudeConsent(id);
        if (cancelled) return;
        setState({ kind: "ready", request });
        setSelected(request.connections[0]?.id ?? null);
      } catch (failure) {
        if (!cancelled) setState({ kind: "failed", code: apiErrorCode(failure) ?? "failed" });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (state.kind !== "loading") headingRef.current?.focus();
  }, [state.kind]);

  async function decide(decision: Decision) {
    if (state.kind !== "ready" || !requestId) return;
    if (decision === "approve" && !selected) return;
    setBusy(decision);
    setError(null);
    try {
      const result = decision === "approve" ? await approveClaudeConsent(requestId, selected as string) : await denyClaudeConsent(requestId);
      if (!result?.redirect_url || !result.complete_token || !isSafeConsentRedirect(result.redirect_url, state.request.connector_host)) {
        setError(t("redirectInvalid"));
        setBusy(null);
        return;
      }
      // busy bleibt gesetzt: die Seite verlässt sich selbst (kein zweiter Klick)
      postConsentCompletion(result.redirect_url, result.complete_token);
    } catch (failure) {
      const code = apiErrorCode(failure);
      setError(code && t.has(`errors.${code}`) ? t(`errors.${code}`) : t("errors.failed"));
      setBusy(null);
    }
  }

  if (state.kind === "loading") {
    return (
      <main className="login-frame">
        <section className="login-panel claude-consent" aria-busy="true">
          <p className="muted" role="status">{t("loading")}</p>
        </section>
      </main>
    );
  }

  if (state.kind === "failed") {
    const code = t.has(`errors.${state.code}`) ? state.code : "failed";
    return (
      <main className="login-frame">
        <section className="login-panel claude-consent" aria-labelledby="claude-consent-title">
          <div className="login-heading">
            <h1 id="claude-consent-title" ref={headingRef} tabIndex={-1}>{t("title")}</h1>
          </div>
          <StatusBanner tone="error" message={t(`errors.${code}`)} />
          <div className="table-actions table-actions-start">
            <a className="button-secondary" href={connectionsHref("claude")}>{t("toConnections")}</a>
          </div>
        </section>
      </main>
    );
  }

  const { request } = state;
  const connection = request.connections.find((item) => item.id === selected) ?? null;
  const unavailable = !request.available || request.connections.length === 0;
  const reason = request.reason ?? (request.connections.length === 0 ? "no_pending_connection" : null);

  return (
    <main className="login-frame">
      <section className="login-panel claude-consent" aria-labelledby="claude-consent-title">
        <div className="login-heading">
          <h1 id="claude-consent-title" ref={headingRef} tabIndex={-1}>{t("title")}</h1>
          <p className="login-subtitle">{t("subtitle", { client: request.client_host, tenant: request.tenant_name })}</p>
        </div>

        <div className="claude-consent-target">
          <span className="field-label">{t("redirectLabel")}</span>
          <strong className="claude-consent-host">{request.redirect_host}</strong>
        </div>

        {unavailable ? (
          <>
            <StatusBanner tone="warning" message={reason && t.has(`reasons.${reason}`) ? t(`reasons.${reason}`) : t("reasons.other")} />
            {error ? <StatusBanner tone="error" message={error} /> : null}
            <div className="table-actions table-actions-start claude-consent-actions">
              <button type="button" className="button-ghost" disabled={busy !== null} onClick={() => void decide("deny")}>
                {t("deny")}
              </button>
              <a className="button-primary" href={connectionsHref("claude")}>{t("toConnections")}</a>
            </div>
          </>
        ) : (
          <>
            {request.connections.length > 1 ? (
              <fieldset className="claude-consent-choices">
                <legend className="field-label">{t("chooseConnection")}</legend>
                {request.connections.map((item) => (
                  <label key={item.id} className="field-radio-option">
                    <input type="radio" name="claude-consent-connection" value={item.id} checked={selected === item.id} onChange={() => setSelected(item.id)} />
                    <span className="claude-area-choice-text">
                      <strong>{item.name}</strong>
                      <AreaList areas={item.summary.areas} />
                    </span>
                  </label>
                ))}
              </fieldset>
            ) : null}
            {connection ? (
              <div className="claude-consent-connection">
                <p>{t.rich("grant", { name: connection.name, strong: (chunks) => <strong>{chunks}</strong> })}</p>
                <ConfigSummaryList summary={connection.summary} />
                <p className="field-help">
                  {connection.expires_at ? t("expires", { date: formatTimestampDate(connection.expires_at) }) : t("expiresUnknown")}
                </p>
              </div>
            ) : null}
            <StatusBanner tone="warning" message={t("notice")} />
            <p className="field-help">{t("readOnly")}</p>
            {error ? <StatusBanner tone="error" message={error} /> : null}
            <div className="table-actions table-actions-start claude-consent-actions">
              <button type="button" className="button-ghost" disabled={busy !== null} onClick={() => void decide("deny")}>
                {t("deny")}
              </button>
              <button type="button" className="button-primary" disabled={busy !== null || !connection} onClick={() => void decide("approve")}>
                {busy === "approve" ? t("approving") : t("approve")}
              </button>
            </div>
          </>
        )}
      </section>
    </main>
  );
}
