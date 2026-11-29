import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { SubprocessorsPage } from "@/components/website/subprocessors-page";

// Öffentlich unter https://<website-domain>/subprocessors (proxy.ts schreibt auf /website/subprocessors
// um, ohne Sitzungsprüfung). Die Liste kommt zur Laufzeit aus GET /api/public/subprocessors.

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("legal.subprocessors.meta");
  return { title: t("title"), description: t("description") };
}

export default function WebsiteSubprocessorsPage() {
  return <SubprocessorsPage />;
}
