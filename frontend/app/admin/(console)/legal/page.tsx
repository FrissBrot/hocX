import { Suspense } from "react";

import { AdminLegal, type WebsiteLegalLinks } from "@/components/admin/admin-legal";
import type { AdminDpaAcceptances, AdminDpaVersion } from "@/components/admin/admin-dpa";
import type { AdminSubprocessorList } from "@/components/admin/admin-subprocessors";
import { frontendRole } from "@/lib/admin-gate";
import { DPA_ACCEPTANCE_STATUSES } from "@/lib/admin/legal";
import { backendFetchWithSession } from "@/lib/api/server";
import { WEBSITE_PAGES } from "@/lib/website/paths";

// Links auf die Rechtstexte der Website. Mit Website-Domain absolut; ohne (Entwicklung, E2E) unter
// /website auf demselben Host - aber nur, wenn dieser Prozess nicht das Admin-Frontend auf einer
// eigenen Domain ist (dort würde /website nach /admin/website umgeschrieben).
function websiteLinks(): WebsiteLegalLinks | null {
  const domain = process.env.TRAEFIK_WEBSITE_DOMAIN?.trim().toLowerCase();
  let base: string;
  if (domain) base = `https://${domain}`;
  else if (!process.env.TRAEFIK_ADMIN_DOMAIN && frontendRole() !== "admin") base = "/website";
  else return null;
  return { privacy: `${base}${WEBSITE_PAGES.privacy}`, terms: `${base}${WEBSITE_PAGES.terms}`, subprocessors: `${base}${WEBSITE_PAGES.subprocessors}` };
}

type SearchParams = Record<string, string | string[] | undefined>;

// Plattform-Admin › Rechtliches: Auftragsbearbeitungsvertrag (Versionen, Annahmen je Organisation) und
// Liste der Unterauftragsbearbeiter (öffentliche Seite der Website). Reiter und Filter in der URL.
export default async function AdminLegalPage({ searchParams }: { searchParams: Promise<SearchParams> }) {
  const params = await searchParams;
  const requested = typeof params.acceptance === "string" ? params.acceptance : "all";
  const status = (DPA_ACCEPTANCE_STATUSES as readonly string[]).includes(requested) ? requested : "all";
  const [versions, acceptances, subprocessors] = await Promise.all([
    backendFetchWithSession<AdminDpaVersion[]>("/api/admin/dpa/versions"),
    backendFetchWithSession<AdminDpaAcceptances>(`/api/admin/dpa/acceptances?status=${status}`),
    backendFetchWithSession<AdminSubprocessorList>("/api/admin/subprocessors"),
  ]);
  return (
    <Suspense fallback={null}>
      <AdminLegal initialVersions={versions} initialAcceptances={acceptances} initialSubprocessors={subprocessors} websiteLinks={websiteLinks()} />
    </Suspense>
  );
}
