"use client";

import { useTranslations } from "next-intl";

import type { CollabConnectionStatus, CollaboratorInfo } from "@/lib/hooks/use-protocol-collaboration";

const AVATAR_COLORS = ["#e07a5f", "#3d8bfd", "#588157", "#9c6ade", "#e8a33d", "#2a9d8f", "#d1495b"];

export function colorForUser(userId: string): string {
  // userId is now a UUID string rather than a small integer, so derive a stable numeric
  // hash from its characters instead of relying on it already being a number.
  let hash = 0;
  for (let i = 0; i < userId.length; i += 1) {
    hash = (hash * 31 + userId.charCodeAt(i)) | 0;
  }
  return AVATAR_COLORS[Math.abs(hash) % AVATAR_COLORS.length];
}

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

export function CollaboratorAvatar({ user }: { user: CollaboratorInfo }) {
  return (
    <span
      className="collab-avatar"
      style={{ backgroundColor: colorForUser(user.user_id) }}
      title={user.display_name}
    >
      {initials(user.display_name)}
    </span>
  );
}

export function CollaborationPresenceBar({ users, connected, status }: { users: CollaboratorInfo[]; connected: boolean; status?: CollabConnectionStatus }) {
  const t = useTranslations("protocols.collaboration");
  // Zustand eindeutig und für Screenreader (Collaboration-Audit F-14): verbunden wird nicht eigens
  // gemeldet, eine Unterbrechung schon - mit dem Hinweis, dass weiter gespeichert wird.
  const state: CollabConnectionStatus = status ?? (connected ? "live" : "reconnecting");
  return (
    <div
      className="collab-presence-bar"
      title={state === "live" ? undefined : t("offlineTitle")}
    >
      {users.map((user) => (
        <CollaboratorAvatar key={user.connection_id ?? user.user_id} user={user} />
      ))}
      <span className={state === "live" ? "visually-hidden" : "collab-presence-offline"} role="status">
        {state === "live" ? t("statusLive") : state === "connecting" ? t("statusConnecting") : t("statusReconnecting")}
      </span>
    </div>
  );
}

export function LockBadge({ holder, onTakeover }: { holder: CollaboratorInfo; onTakeover?: () => void }) {
  const t = useTranslations("protocols.collaboration");
  // Eigene Sperre in einem anderen Tab/Gerät (F-06): benennen und Übernahme anbieten
  if (holder.own_other_connection) {
    return (
      <span className="collab-lock-badge" style={{ borderColor: colorForUser(holder.user_id) }}>
        🔒 {t("editingLockedByOwnOther")}
        {onTakeover ? (
          <button
            type="button"
            className="collab-lock-takeover"
            onClick={(event) => {
              event.stopPropagation();
              onTakeover();
            }}
          >
            {t("takeoverHere")}
          </button>
        ) : null}
      </span>
    );
  }
  return (
    <span className="collab-lock-badge" style={{ borderColor: colorForUser(holder.user_id) }}>
      🔒 {t("editingLockedBy", { name: holder.display_name })}
    </span>
  );
}
