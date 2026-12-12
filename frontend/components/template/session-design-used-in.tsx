"use client";

// Wer eine Sitzungsgestaltung sonst noch verwendet: gemeinsam für den Reiter PDF/Einladung der
// Sitzungsvorlage (session-design-view.tsx) und «Design ändern» im Protokoll (Designer D4), damit
// beide Wege dieselben Hinweise zeigen.

import Link from "next/link";
import type { Route } from "next";
import { useTranslations } from "next-intl";

import type { SessionDesign } from "@/lib/documents/api";

type Props = { design: SessionDesign; sessionTemplateId: string; className?: string };

export function SessionDesignUsage({ design, sessionTemplateId, className }: Props) {
  const t = useTranslations("templates.studio");
  const others = design.used_in.filter((ref) => ref.id !== sessionTemplateId);
  const isDefault = design.source !== "protocol_template";
  return (
    <p className={className}>
      {design.owned ? (
        t("design.usage.only")
      ) : others.length > 0 ? (
        <>
          {t("design.usage.alsoIn")}{" "}
          {others.map((ref, index) => (
            <span key={ref.id}>
              {index > 0 ? ", " : ""}
              <Link href={`/templates/${ref.id}` as Route}>{ref.name}</Link>
            </span>
          ))}
        </>
      ) : (
        t("design.usage.onlyFallback")
      )}
      {isDefault ? ` ${t("design.usage.default")}` : ""}
    </p>
  );
}
