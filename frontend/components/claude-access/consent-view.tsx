"use client";

import { ReactNode, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { ClaudeIcon } from "@/components/claude-access/claude-icons";
import { useSummaryBlocks } from "@/components/claude-access/shared";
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
  const tAccess = useTranslations("claudeAccess");
  const summaryBlocks = useSummaryBlocks();
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [requestId, setRequestId] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState<Decision | null>(null);
  const [error, setError] = useState<{ stopped: boolean; text: string } | null>(null);
  const [account, setAccount] = useState<{ email: string; name: string } | null>(null);
  // Logo des eigenen Vereins aus der Sitzung (authentifizierte Route /api/tenants/{id}/profile-image)
  const [tenantLogo, setTenantLogo] = useState<string | null>(null);
  const [openAreas, setOpenAreas] = useState<Record<string, boolean>>({});
  const [phone, setPhone] = useState(false);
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
        setAccount(session.user ? { email: session.user.email, name: session.user.display_name } : null);
        setTenantLogo(session.current_tenant?.profile_image_url ?? null);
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

  // Smartphone: Bereiche eingeklappt (ein Tipp zeigt die Details), Desktop: offen
  useEffect(() => {
    setPhone(typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(max-width: 640px)").matches);
  }, []);

  async function decide(decision: Decision) {
    if (state.kind !== "ready" || !requestId) return;
    if (decision === "approve" && !selected) return;
    setBusy(decision);
    setError(null);
    try {
      const result = decision === "approve" ? await approveClaudeConsent(requestId, selected as string, t("stepUpReason")) : await denyClaudeConsent(requestId);
      if (!result?.redirect_url || !result.complete_token || !isSafeConsentRedirect(result.redirect_url, state.request.connector_host)) {
        setError({ stopped: true, text: t("redirectInvalid") });
        setBusy(null);
        return;
      }
      // busy bleibt gesetzt: die Seite verlässt sich selbst (kein zweiter Klick)
      postConsentCompletion(result.redirect_url, result.complete_token);
    } catch (failure) {
      const code = apiErrorCode(failure);
      setError({ stopped: false, text: code && t.has(`errors.${code}`) ? t(`errors.${code}`) : t("errors.failed") });
      setBusy(null);
    }
  }

  if (state.kind === "loading") {
    return (
      <ConsentFrame>
        <ConsentLogos client={null} tenant={null} link="link" />
        <div className="claude-consent-heading">
          <h1 id="claude-consent-title">{t("title")}</h1>
        </div>
        <div className="claude-consent-skeleton" role="status" aria-busy="true">
          <span aria-hidden="true" />
          <span aria-hidden="true" />
          <span aria-hidden="true" />
          <span aria-hidden="true" />
          <span className="claude-consent-skeleton-text">{t("loading")}</span>
        </div>
      </ConsentFrame>
    );
  }

  if (state.kind === "failed") {
    const code = t.has(`errors.${state.code}`) ? state.code : "failed";
    const expired = code === "claude_consent_not_found" || code === "invalid_request";
    return (
      <ConsentFrame
        actions={<a className="button-primary" href={connectionsHref("claude")}>{t("toConnections")}</a>}
      >
        <ConsentLogos client={null} tenant={null} link="clock" />
        <div className="claude-consent-heading">
          <h1 id="claude-consent-title" ref={headingRef} tabIndex={-1}>{t("title")}</h1>
        </div>
        <ConsentBanner tone={expired ? "neutral" : "danger"} title={expired ? t("expiredTitle") : t("errorTitle")} text={t(`errors.${code}`)} />
      </ConsentFrame>
    );
  }

  const { request } = state;
  const connection = request.connections.find((item) => item.id === selected) ?? null;
  const unavailable = !request.available || request.connections.length === 0;
  const reason = request.reason ?? (request.connections.length === 0 ? "no_pending_connection" : null);
  const noPending = unavailable && reason === "no_pending_connection";
  const strong = (chunks: ReactNode) => <strong>{chunks}</strong>;
  const busyNow = busy !== null;
  const guarantees = new Set([
    tAccess("summary.onlyFinal"), tAccess("summary.noFines"), tAccess("summary.textOnly"), tAccess("summary.masked"),
    tAccess("summary.noPeopleLists"), tAccess("summary.previewOnly"),
  ]);

  const header = (
    <>
      <ConsentLogos client={request.client_host} tenant={request.tenant_name} logo={tenantLogo} link={unavailable ? (noPending ? "minus" : "x") : "link"} />
      <div className="claude-consent-heading">
        <h1 id="claude-consent-title" ref={headingRef} tabIndex={-1}>{t("title")}</h1>
        <p id="claude-consent-subtitle">{t.rich("leadRich", { client: request.client_host, tenant: request.tenant_name, strong })}</p>
        {account ? (
          <span className="claude-consent-account">
            <span className="claude-consent-avatar" aria-hidden="true">{initials(account.name || account.email)}</span>
            <span className="claude-consent-account-text">{t.rich("signedInAs", { email: account.email, strong })}</span>
          </span>
        ) : null}
      </div>
    </>
  );

  const redirect = (
    <p className="claude-consent-redirect">
      <ClaudeIcon name="lock" size={16} />
      <span>{t("redirectNext")}</span>
      <strong className="claude-consent-host">{request.redirect_host}</strong>
    </p>
  );

  if (unavailable) {
    const deny = (
      <button type="button" className="button-secondary" disabled={busyNow} onClick={() => void decide("deny")}>
        {noPending ? t("deny") : t("backToClaude")}
      </button>
    );
    const toConnections = (
      <a className={noPending ? "button-primary" : "button-secondary"} href={connectionsHref("claude")}>
        {noPending ? t("prepare") : t("toConnections")}
      </a>
    );
    return (
      <ConsentFrame actions={noPending ? <>{deny}{toConnections}</> : <>{toConnections}{deny}</>}>
        {header}
        <ConsentBanner tone="warning" title={noPending ? t("noPendingTitle") : t("unavailableTitle")}
          text={reason && t.has(`reasons.${reason}`) ? t(`reasons.${reason}`) : t("reasons.other")} />
        {error ? <ConsentBanner tone="danger" title={error.stopped ? t("stoppedTitle") : t("errorTitle")} text={error.text} /> : null}
        {redirect}
      </ConsentFrame>
    );
  }

  return (
    <ConsentFrame
      actions={
        <>
          <button type="button" className="button-secondary" disabled={busyNow} onClick={() => void decide("deny")}>
            {t("deny")}
          </button>
          <button type="button" className="button-primary claude-consent-approve" disabled={busyNow || !connection} aria-busy={busy === "approve"}
            onClick={() => void decide("approve")}>
            {busy === "approve" ? <span className="claude-consent-spinner" aria-hidden="true" /> : null}
            {busy === "approve" ? t("approving") : t("approve")}
          </button>
        </>
      }
    >
      {header}
      {error ? <ConsentBanner tone="danger" title={error.stopped ? t("stoppedTitle") : t("errorTitle")} text={error.text} /> : null}
      <ul className="claude-consent-promises">
        {(["readOnly", "noFinance", "revoke"] as const).map((key) => (
          <li key={key}>
            <span className="claude-consent-promise-icon" aria-hidden="true"><ClaudeIcon name={key === "readOnly" ? "eye" : key === "noFinance" ? "cash" : "undo"} size={17} strokeWidth={2} /></span>
            <span className="claude-consent-promise-text">
              <strong>{t(`promises.${key}.title`)}</strong>
              <span>{t(`promises.${key}.text`)}</span>
            </span>
          </li>
        ))}
      </ul>
      {request.connections.length > 1 ? (
        <fieldset className="claude-consent-choices">
          <legend>{t("chooseConnection")}</legend>
          {request.connections.map((item) => (
            <label key={item.id} className={selected === item.id ? "claude-consent-choice claude-consent-choice-on" : "claude-consent-choice"}>
              <input type="radio" name="claude-consent-connection" value={item.id} checked={selected === item.id} onChange={() => setSelected(item.id)} />
              <span className="claude-consent-choice-text">
                <strong>{item.name}</strong>
                <span>{item.summary.areas.map((area) => tAccess(`areas.${area}`)).join(", ") || tAccess("summary.noAreas")}</span>
              </span>
            </label>
          ))}
        </fieldset>
      ) : null}
      {connection ? (
        <section className="claude-consent-grant" aria-label={t("detailLabel")}>
          <div className="claude-consent-grant-head">
            <span className="claude-consent-grant-name">
              <span className="field-label">{t("connectionLabel")}</span>
              <strong>{connection.name}</strong>
            </span>
            {connection.expires_at ? (
              <span className="claude-consent-until">
                <ClaudeIcon name="events" size={14} strokeWidth={2} />
                {t("validUntil", { date: formatTimestampDate(connection.expires_at) })}
              </span>
            ) : null}
          </div>
          {summaryBlocks(connection.summary).map((block) => {
            const key = `${connection.id}:${block.area}`;
            const open = openAreas[key] ?? !phone;
            const panelId = `claude-consent-area-${block.area}`;
            return (
              <div key={block.area} className="claude-consent-area">
                <button type="button" className="claude-consent-area-toggle" aria-expanded={open} aria-controls={panelId}
                  onClick={() => setOpenAreas((current) => ({ ...current, [key]: !open }))}>
                  <span className="claude-consent-area-icon" aria-hidden="true"><ClaudeIcon name={block.area} size={19} strokeWidth={1.8} /></span>
                  <span className="claude-consent-area-text">
                    <strong>{tAccess(`areas.${block.area}`)}</strong>
                    {!open ? <span>{block.lines.join(" · ")}</span> : null}
                  </span>
                  <span className={open ? "claude-consent-chevron claude-consent-chevron-open" : "claude-consent-chevron"} aria-hidden="true">
                    <ClaudeIcon name="chevron" size={20} strokeWidth={2} />
                  </span>
                </button>
                {open ? (
                  <ul id={panelId} className="claude-consent-area-lines">
                    {block.lines.map((line) => (
                      <li key={line} className={guarantees.has(line) ? "claude-consent-line-ok" : undefined}>
                        <ClaudeIcon name={guarantees.has(line) ? "check" : "dot"} size={15} strokeWidth={2.2} />
                        <span>{line}</span>
                      </li>
                    ))}
                  </ul>
                ) : null}
              </div>
            );
          })}
          <p className="claude-consent-revoke">{t("revokeHint")}</p>
        </section>
      ) : null}
      <p className="claude-consent-info">
        <ClaudeIcon name="info" size={18} strokeWidth={1.9} />
        <span>{t("info")}</span>
      </p>
      {redirect}
    </ConsentFrame>
  );
}

/** Rahmen der Seite: Karte (Desktop) bzw. ganzer Bildschirm mit fester Aktionsleiste unten (Smartphone). */
function ConsentFrame({ children, actions }: { children: ReactNode; actions?: ReactNode }) {
  return (
    <main className="claude-consent-stage">
      <section className="claude-consent-card" aria-labelledby="claude-consent-title">
        {children}
        {actions ? <div className="claude-consent-actions">{actions}</div> : null}
      </section>
    </main>
  );
}

function ConsentBanner({ tone, title, text }: { tone: "danger" | "warning" | "neutral"; title: string; text: string }) {
  return (
    <div className={`claude-consent-banner claude-consent-banner-${tone}`} role={tone === "danger" ? "alert" : "status"}>
      <ClaudeIcon name={tone === "neutral" ? "clock" : tone === "warning" ? "info" : "alert"} size={20} strokeWidth={2} />
      <span>
        <strong>{title}</strong>
        <span>{text}</span>
      </span>
    </div>
  );
}

function initials(value: string): string {
  const parts = value.replace(/@.*/, "").split(/[\s._-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts[1]?.[0] ?? "")).toUpperCase() || "?";
}

/**
 * Client ⇄ Organisation; das Zeichen dazwischen zeigt den Zustand (verbinden, fehlt, gesperrt, abgelaufen). Rein dekorativ.
 * Rechts das Logo der Organisation (nur nach Anmeldung bekannt, kommt über die authentifizierte
 * Logo-Route), sonst ihre Initialen.
 */
function ConsentLogos({ client, tenant, logo = null, link }: { client: string | null; tenant: string | null; logo?: string | null; link: "link" | "minus" | "x" | "clock" }) {
  const [logoFailed, setLogoFailed] = useState(false);
  const showLogo = Boolean(logo) && !logoFailed;
  return (
    <div className="claude-consent-logos" aria-hidden="true">
      <span className="claude-consent-logo claude-consent-logo-client" title={client ?? undefined}>
        <ClaudeIcon name="spark" size={28} strokeWidth={0} />
      </span>
      <span className="claude-consent-link">
        <span className={`claude-consent-link-badge claude-consent-link-${link}`}>
          <ClaudeIcon name={link === "link" ? "link" : link === "minus" ? "minus" : link === "x" ? "close" : "clock"} size={14} strokeWidth={2.4} />
        </span>
      </span>
      {showLogo ? (
        <span className="claude-consent-logo claude-consent-logo-org claude-consent-logo-image">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={logo as string} alt="" onError={() => setLogoFailed(true)} />
        </span>
      ) : (
        <span className="claude-consent-logo claude-consent-logo-org">{tenant ? initials(tenant) : "hX"}</span>
      )}
    </div>
  );
}
