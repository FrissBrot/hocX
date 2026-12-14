import type { Route } from "next";
import Link from "next/link";
import { useTranslations } from "next-intl";

/** «Wer fehlt?» (1.16): von einer Stufe der Sicherheitsseite zum passenden Filter unter
 * Zugriff › Wer hat Zugriff. Nur sichtbar, solange jemand die Pflicht noch nicht erfüllt. */
export function WhoMissingLink({ kind, count }: { kind: "mfa" | "passkey"; count: number }) {
  const t = useTranslations("users");
  if (count <= 0) return null;
  return (
    <Link className="button-ghost" href={`/users?missing=${kind}` as Route}>
      {t("access.whoMissing", { count })}
    </Link>
  );
}
