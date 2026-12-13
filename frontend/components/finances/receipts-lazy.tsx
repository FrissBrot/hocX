"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";

/**
 * Leichter Einstieg der Belegablage (1.16) für die Kasse: Zeilenknopf und Dateiauswahl liegen im
 * Startbündel von /finances, Liste, Dialog, Upload und Vorschau (./receipts) lädt erst
 * `loadReceipts()` beim Öffnen (import(), kein next/dynamic; Bundle-Budget /finances).
 */

/** Dateiauswahl: PDF und Bilder (HEIC vom Smartphone wandelt der Server in JPEG um). */
export const RECEIPT_ACCEPT = "application/pdf,.pdf,image/jpeg,image/png,image/webp,image/gif,image/heic,image/heif,.heic,.heif";

type ReceiptsModule = typeof import("./receipts");

let pending: Promise<ReceiptsModule> | null = null;

export function loadReceipts(): Promise<ReceiptsModule> {
  pending ??= import("./receipts").catch((error) => {
    // Netzfehler beim Nachladen: beim nächsten Versuch erneut laden
    pending = null;
    throw error;
  });
  return pending;
}

/** Modul der Belegablage, sobald `active` (Formular/Dialog offen); vorher null. */
export function useReceiptsModule(active: boolean): ReceiptsModule | null {
  const [loaded, setLoaded] = useState<ReceiptsModule | null>(null);
  useEffect(() => {
    if (!active || loaded) return;
    let cancelled = false;
    loadReceipts()
      .then((module) => { if (!cancelled) setLoaded(module); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [active, loaded]);
  return loaded;
}

/** Knopf in einer Buchungszeile: Anzahl Belege, öffnet den Dialog. */
export function ReceiptCountButton({ count, description, onClick }: { count: number; description: string; onClick: () => void }) {
  const t = useTranslations("finances");
  const label = t("receipts.openNamed", { count, description });
  return (
    <button
      type="button"
      className={`button-icon-soft-sm finance-receipt-count${count > 0 ? " finance-receipt-count-has" : ""}`}
      onClick={onClick}
      // Beim Überfahren schon laden, damit der Dialog ohne Wartezeit aufgeht
      onPointerEnter={() => void loadReceipts().catch(() => undefined)}
      aria-label={label}
      title={label}
    >
      <ActionIcon name="receipt" />
      {count > 0 ? <span className="finance-receipt-count-number">{count}</span> : null}
    </button>
  );
}
