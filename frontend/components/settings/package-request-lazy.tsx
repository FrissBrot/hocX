"use client";

// «Paket anfragen» und der Reiter «Assistent» von Abo & Nutzung (1.17 B2) erst laden, wenn sie
// erscheinen: Abo & Nutzung teilt seinen Chunk mit allen Einstellungsseiten der Organisation
// (Bundle-Budget /tenant-settings*). Gleiche Props wie die Originale.
import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import type { PackageRequestKind } from "@/components/settings/package-request";

type PackageRequestPanelComponent = typeof import("@/components/settings/package-request").PackageRequestPanel;
type TenantAssistantTabComponent = typeof import("@/components/settings/tenant-assistant-tab").TenantAssistantTab;

export function LazyPackageRequestPanel({ kind }: { kind: PackageRequestKind }) {
  const [Panel, setPanel] = useState<PackageRequestPanelComponent | null>(null);
  useEffect(() => {
    let cancelled = false;
    void import("@/components/settings/package-request").then((loaded) => {
      if (!cancelled) setPanel(() => loaded.PackageRequestPanel);
    });
    return () => {
      cancelled = true;
    };
  }, []);
  // Wie das Panel selbst, solange seine Daten laden: nichts anzeigen
  return Panel ? <Panel kind={kind} /> : null;
}

export function LazyTenantAssistantTab() {
  const t = useTranslations("tenantSettings.aboAssistant");
  const [Tab, setTab] = useState<TenantAssistantTabComponent | null>(null);
  useEffect(() => {
    let cancelled = false;
    void import("@/components/settings/tenant-assistant-tab").then((loaded) => {
      if (!cancelled) setTab(() => loaded.TenantAssistantTab);
    });
    return () => {
      cancelled = true;
    };
  }, []);
  // Gleicher Ladezustand wie der Reiter, solange er seine Daten holt
  return Tab ? <Tab /> : <section className="card"><div className="muted">{t("loading")}</div></section>;
}
