"use client";

import { useLocale, useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { inboxSubtitle, inboxTitle } from "@/lib/inbox/inbox-model";
import { formatDate, formatDateTime } from "@/lib/utils/format";
import type { InboxItem } from "@/types/api";

/** Mitteilung ohne eigenes Ziel in der App (Mitteilung des Betreibers, Hinweis zu einer Verletzung
 * der Datensicherheit, Erinnerungen ohne Link): Text des Betreibers als reiner Text, nie als HTML. */
export function InboxDetailModal({ item, onClose }: { item: InboxItem | null; onClose: () => void }) {
  const t = useTranslations("inbox");
  const locale = useLocale();
  if (!item) return null;
  const message = typeof item.params.message === "string" ? item.params.message : "";
  const subtitle = inboxSubtitle(item, t, (iso) => formatDate(iso));
  return (
    <Modal open title={inboxTitle(item, t)} description={formatDateTime(item.updated_at, locale)} onClose={onClose}>
      <div className="inbox-detail">
        {subtitle ? <p className="muted">{subtitle}</p> : null}
        {typeof item.params.reference === "string" ? <p className="muted">{t("detail.reference", { reference: item.params.reference })}</p> : null}
        {message ? <p className="inbox-detail-message">{message}</p> : null}
      </div>
    </Modal>
  );
}
