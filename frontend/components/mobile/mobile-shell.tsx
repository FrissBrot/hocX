"use client";

import Link from "next/link";
import type { Route } from "next";
import { createContext, CSSProperties, ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import { useTranslations } from "next-intl";

import { MobileIcon, MobileIconName } from "@/components/mobile/mobile-icons";
import { isTodoOverdue } from "@/components/mobile/mobile-utils";
import { MobileAvatar, MobileListRow } from "@/components/mobile/mobile-ui";
import { buildNav, buildSettingsNav, formatRoleLabel, isNavLinkActive, type NavGroup, SETTINGS_GROUP, SETTINGS_HREF } from "@/components/ui/app-shell-nav";
import { NavIcon } from "@/components/ui/nav-icons";
import { ActionMenu } from "@/components/ui/action-menu";
import { useDashboardQuickActions } from "@/lib/dashboard/quick-actions-store";
import { InboxIcon } from "@/components/notifications/inbox-icons";
import { useInboxUnread } from "@/lib/inbox/inbox-store";
import { browserApiFetch } from "@/lib/api/client";
import { useVisibleInterval } from "@/lib/hooks/use-visible-interval";
import type { SessionInfo, TodoListItem } from "@/types/api";
import { can } from "@/lib/permissions";

type ThemePreference = "light" | "dark" | "auto";

// Badge am Todos-Tab: Anzahl eigener ueberfaelliger Todos. Modulweit zwischengespeichert, weil die
// Tableiste bei jedem Seitenwechsel neu gemountet wird - frisch gezaehlt wird nach OVERDUE_REFRESH_MS,
// beim Zurueckkehren in den Tab (useVisibleInterval) und beim Betreten/Verlassen der Todos.
const OVERDUE_REFRESH_MS = 5 * 60_000;
let overdueCache: { userId: string | null; count: number; at: number } | null = null;
let lastInTodos: boolean | null = null;

const MobileSessionContext = createContext<SessionInfo | null>(null);
const MobileMoreContext = createContext<() => void>(() => {});

/** Aktuelle Session fuer Mobile-Ansichten (Benutzer-ID fuer "Meine", Rolle fuer Schreibrechte). */
export function useMobileSession(): SessionInfo | null {
  return useContext(MobileSessionContext);
}

/** Oeffnet das "Mehr"-Panel - Ziel des "‹ Mehr"-Zurueck-Buttons der Bereichsseiten. */
export function useOpenMore(): () => void {
  return useContext(MobileMoreContext);
}

// Bereiche unter "Mehr": dieselbe rollenabhaengige Navigation wie die Desktop-Sidebar
// (buildNav), ohne Übersicht/Termine/Todos (eigene Tabs; «Meine Aufgaben» zeigt der Pendenzen-Tab).
// Bussen stehen seit der neuen Einteilung selbst in der Kasse. Wie am Computer stehen die
// Einstellungen nicht einzeln, sondern als ein Eintrag «Einstellungen» (Übersicht /settings).
const TAB_ROUTES = new Set(["/", "/my-tasks", "/events", "/todos"]);

export function mobileMoreGroups(session: SessionInfo | null): NavGroup[] {
  const groups: NavGroup[] = buildNav(session)
    .filter((group) => group.titleKey !== null)
    .map((group) => ({
      titleKey: group.titleKey as string,
      links: group.links.filter((link) => !TAB_ROUTES.has(link.href)),
    }))
    .filter((group) => group.links.length > 0);
  // Einrichtung (1.11): Admins die Vereinsübersicht, sonst die eigenen Schritte im Profil
  if (session) {
    groups.push({
      titleKey: "groups.setup",
      links: [{ href: can(session, "settings.manage") ? "/tenant-settings/setup" : "/profile/setup", labelKey: "setup", icon: "todos", match: [] }],
    });
  }
  if (buildSettingsNav(session).length > 0) {
    groups.push({ titleKey: SETTINGS_GROUP, links: [{ href: SETTINGS_HREF, labelKey: "settingsOverview", icon: "tenant", match: [] }] });
  }
  return groups;
}

type TabKey = "overview" | "events" | "todos" | "more";

type Tab = { key: TabKey; href: string | null; icon: MobileIconName; labelKey: string };

// Nur die Bereiche aus dem Mobile-Design. Alle anderen Seiten bleiben per Link erreichbar,
// tauchen in der mobilen Navigation aber bewusst nicht auf (nicht fuers Handy optimiert).
function buildTabs(session: SessionInfo | null): Tab[] {
  return [
    { key: "overview", href: "/", icon: "overview", labelKey: "tabs.overview" },
    // Termine sind auch mit reinem Leserecht sichtbar (Leseansicht ohne Bearbeiten).
    ...(can(session, "meetings.read") ? [{ key: "events" as const, href: "/events", icon: "calendar" as const, labelKey: "tabs.events" }] : []),
    { key: "todos", href: "/todos", icon: "todos", labelKey: "tabs.todos" },
    { key: "more", href: null, icon: "menu", labelKey: "tabs.more" },
  ];
}

function activeTabFor(pathname: string): TabKey | null {
  if (pathname === "/" || pathname.startsWith("/statistics")) return "overview";
  if (pathname === "/events" || pathname.startsWith("/events/")) return "events";
  if (pathname === "/todos" || pathname.startsWith("/todos/")) return "todos";
  // Alle Bereiche unter "Mehr" (Protokolle, Finanzen, Fotos ...).
  return "more";
}

/** Kontexte der Mobile-Ansichten (Session, «Mehr» öffnen). Die App-Shell rendert sie in beiden
 * Ansichten, damit der Seiteninhalt beim Wechsel Desktop/Mobil an derselben Stelle im Baum bleibt. */
export function MobileShellProviders({ session, onOpenMore, children }: { session: SessionInfo | null; onOpenMore: () => void; children: ReactNode }) {
  return (
    <MobileSessionContext.Provider value={session}>
      <MobileMoreContext.Provider value={onOpenMore}>{children}</MobileMoreContext.Provider>
    </MobileSessionContext.Provider>
  );
}

/**
 * Tableiste der Mobile-Shell (bis 900 px). Rahmen, Inhalt und «Mehr»-Panel setzt die App-Shell
 * zusammen (app-shell.tsx); hier nur die Tabs samt Badge der überfälligen Todos.
 */
export function MobileTabBar({
  session,
  moreOpen,
  onMoreOpenChange,
}: {
  session: SessionInfo | null;
  moreOpen: boolean;
  onMoreOpenChange: (open: boolean | ((open: boolean) => boolean)) => void;
}) {
  const t = useTranslations("mobile");
  const pathname = usePathname();
  const userId = session?.user?.id != null ? String(session.user.id) : null;
  const [overdueCount, setOverdueCount] = useState(() =>
    overdueCache && overdueCache.userId === userId ? overdueCache.count : 0
  );
  const tabs = buildTabs(session);
  // Übersicht (1.12): Schnellaktionen des Schwerpunkts als «+» in dieser Leiste statt einer zweiten Leiste
  const quickActions = useDashboardQuickActions();
  const showQuick = pathname === "/" && quickActions.length > 0;
  const activeTab: TabKey | null = moreOpen ? "more" : activeTabFor(pathname);
  // Benachrichtigungen (1.11): Zähler am Reiter «Mehr», dort steht der Eintrag «Benachrichtigungen»
  const { unread: inboxUnread } = useInboxUnread(Boolean(session?.user));
  const tInbox = useTranslations("inbox");

  // Badge am Todos-Tab: eigene ueberfaellige Todos. Best effort - ohne Antwort bleibt der
  // Tab einfach ohne Zahl, ein Fehler hier darf die Navigation nie blockieren.
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);
  const loadOverdue = useCallback(() => {
    browserApiFetch<TodoListItem[]>("/api/todos/my?limit=500")
      .then((todos) => {
        const count = (todos ?? []).filter(isTodoOverdue).length;
        overdueCache = { userId, count, at: Date.now() };
        if (mountedRef.current) setOverdueCount(count);
      })
      .catch(() => {});
  }, [userId]);

  const inTodos = pathname.startsWith("/todos");
  useEffect(() => {
    const changedTodosArea = lastInTodos !== null && lastInTodos !== inTodos;
    lastInTodos = inTodos;
    const cache = overdueCache;
    if (changedTodosArea || !cache || cache.userId !== userId || Date.now() - cache.at > OVERDUE_REFRESH_MS) {
      loadOverdue();
    } else {
      setOverdueCount(cache.count);
    }
  }, [inTodos, loadOverdue, userId]);
  useVisibleInterval(loadOverdue, OVERDUE_REFRESH_MS);

  return (
    <nav className="mobile-tabbar" aria-label={t("tabs.ariaLabel")} style={{ "--mobile-tabs": tabs.length + (showQuick ? 1 : 0) } as CSSProperties}>
      {tabs.map((tab, index) => {
        const active = activeTab === tab.key;
        const badge = tab.key === "todos" && overdueCount > 0 ? overdueCount : tab.key === "more" && inboxUnread > 0 ? inboxUnread : null;
        const inner = (
          <>
            <span className="mobile-tab-icon">
              <MobileIcon name={tab.icon} size={24} strokeWidth={1.9} />
              {badge ? (
                <span className={`mobile-tab-badge${tab.key === "more" ? " mobile-tab-badge-accent" : ""}`} aria-label={tab.key === "more" ? tInbox("bellUnread", { count: badge }) : t("tabs.overdueBadge", { count: badge })}>
                  {badge}
                </span>
              ) : null}
            </span>
            <span className="mobile-tab-label">{t(tab.labelKey)}</span>
          </>
        );
        const className = `mobile-tab${active ? " mobile-tab-active" : ""}`;
        const quick =
          showQuick && index === 0 ? (
            <div key="quick" className="mobile-tab-quick">
              <ActionMenu
                items={quickActions.map((action) => ({ label: action.label, onClick: action.onSelect }))}
                ariaLabel={t("tabs.quickActions")}
                icon={<span className="mobile-tab-quick-icon">+</span>}
                triggerClassName="mobile-tab mobile-tab-quick-trigger"
              />
            </div>
          ) : null;
        const element = tab.href ? (
          <Link
            key={tab.key}
            href={tab.href as Route}
            className={className}
            aria-current={active ? "page" : undefined}
            onClick={() => onMoreOpenChange(false)}
          >
            {inner}
          </Link>
        ) : (
          <button key={tab.key} type="button" className={className} aria-pressed={active} onClick={() => onMoreOpenChange((open) => !open)}>
            {inner}
          </button>
        );
        return quick ? [element, quick] : element;
      })}
    </nav>
  );
}

export function MobileMorePanel({
  session,
  themePreference,
  themeReady,
  onSelectTheme,
  onOpenProfile,
  onOpenSearch,
  onLogout,
}: {
  session: SessionInfo | null;
  themePreference: ThemePreference;
  themeReady: boolean;
  onSelectTheme: (theme: ThemePreference) => void;
  onOpenProfile: () => void;
  onOpenSearch: () => void;
  onLogout: () => void;
}) {
  const t = useTranslations("mobile");
  const tNav = useTranslations("nav");
  const tCommon = useTranslations("common");
  const pathname = usePathname();
  const name = session?.user?.display_name ?? "…";
  const subtitle = [session?.current_tenant?.name, formatRoleLabel(session, tNav)].filter(Boolean).join(" · ");
  const themes: [ThemePreference, string][] = [
    ["light", tNav("themeLight")],
    ["dark", tNav("themeDark")],
    ["auto", tNav("themeAuto")],
  ];

  return (
    <div className="mobile-page mobile-more">
      <h1 className="mobile-page-title mobile-more-title">{t("tabs.more")}</h1>
      {/* 1.11: Einstieg in «Mein Profil» über die eigene Karte (Design «hocX Profil Mobile») */}
      <button type="button" className="mobile-card mobile-more-profile" onClick={onOpenProfile}>
        <MobileAvatar name={name} size="lg" />
        <span className="mobile-more-profile-text">
          <span className="visually-hidden">{tNav("myProfile")}: </span>
          <span className="mobile-more-profile-name">{name}</span>
          <span className="mobile-muted-sm">{subtitle}</span>
        </span>
        <MobileIcon name="chevronRight" size={16} strokeWidth={2.2} className="mobile-list-row-chevron" />
      </button>

      <button type="button" className="mobile-card global-search-mobile-trigger" onClick={onOpenSearch}>
        <svg width="18" height="18" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <circle cx="7" cy="7" r="5.25" stroke="currentColor" strokeWidth="1.5" />
          <path d="M11 11L14.5 14.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
        <span>{tCommon("globalSearch")}</span>
      </button>

      <InboxMoreRow active={pathname === "/notifications"} />

      {mobileMoreGroups(session).map((group) => (
        <MobileGroup key={group.titleKey} label={tNav(group.titleKey!)}>
          {group.links.map((link) => (
            <Link
              key={link.href}
              href={link.href as Route}
              className={`mobile-list-row${isNavLinkActive(link, pathname) ? " mobile-list-row-current" : ""}`}
            >
              <NavIcon name={link.icon} className="mobile-list-row-navicon" />
              <span className="mobile-list-row-label">{tNav(link.labelKey)}</span>
              <MobileIcon name="chevronRight" size={16} strokeWidth={2.2} className="mobile-list-row-chevron" />
            </Link>
          ))}
        </MobileGroup>
      ))}

      <MobileGroup label={tNav("appearance")}>
        {themes.map(([value, label]) => (
          <MobileListRow
            key={value}
            label={label}
            onClick={() => onSelectTheme(value)}
            chevron={false}
            trailing={themeReady && themePreference === value ? <MobileIcon name="check" className="mobile-list-row-check" /> : null}
          />
        ))}
      </MobileGroup>

      <MobileGroup label={t("more.account")}>
        <MobileListRow label={tNav("myProfile")} onClick={onOpenProfile} />
        <button type="button" className="mobile-list-row mobile-list-row-danger" onClick={onLogout}>
          <span className="mobile-list-row-label">{tNav("logout")}</span>
        </button>
      </MobileGroup>

    </div>
  );
}

export function MobileGroup({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="mobile-group">
      <div className="mobile-group-label">{label}</div>
      <div className="mobile-card mobile-group-card">{children}</div>
    </div>
  );
}

/** Eintrag «Benachrichtigungen» im Bereich «Mehr» (1.11) mit Zahl der ungelesenen. */
function InboxMoreRow({ active }: { active: boolean }) {
  const t = useTranslations("inbox");
  const { unread } = useInboxUnread();
  return (
    <div className="mobile-card mobile-group-card">
      <Link href={"/notifications" as Route} className={`mobile-list-row${active ? " mobile-list-row-current" : ""}`}>
        <InboxIcon name="bell" size={18} />
        <span className="mobile-list-row-label">{t("title")}</span>
        {unread > 0 ? <span className="mobile-inbox-count">{unread}<span className="visually-hidden"> {t("unreadSuffix")}</span></span> : null}
        <MobileIcon name="chevronRight" size={16} strokeWidth={2.2} className="mobile-list-row-chevron" />
      </Link>
    </div>
  );
}
