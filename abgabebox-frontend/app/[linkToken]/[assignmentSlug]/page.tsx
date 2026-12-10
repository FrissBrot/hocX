import { notFound, redirect, RedirectType } from "next/navigation";
import Link from "next/link";
import { getTranslations } from "next-intl/server";

import { FeatureDisabledNotice } from "@/components/feature-disabled-notice";
import { AbgabeboxFeatureDisabledError, getAssignmentDetail, listElements, type AssignmentDetailPublic, type ElementPublic } from "@/lib/api";
import { formatDate } from "@/lib/format";

const COLORS = 4;

export default async function AssignmentElementsPage({
  params,
}: {
  params: Promise<{ linkToken: string; assignmentSlug: string }>;
}) {
  const { linkToken, assignmentSlug } = await params;
  let assignment: AssignmentDetailPublic | null;
  let elements: ElementPublic[] | null;
  try {
    [assignment, elements] = await Promise.all([
      getAssignmentDetail(linkToken, assignmentSlug),
      listElements(linkToken, assignmentSlug),
    ]);
  } catch (error) {
    // Direkt geteilter Link, Abgabebox des Vereins abgeschaltet: wie die Abgabenliste.
    if (error instanceof AbgabeboxFeatureDisabledError) {
      const tAssignments = await getTranslations("abgabebox.assignments");
      return <FeatureDisabledNotice title={tAssignments("disabledTitle")} hint={tAssignments("disabledHint")} />;
    }
    throw error;
  }
  if (assignment === null || elements === null) {
    notFound();
  }
  // Nur ein offenes Dokument (z. B. Einzelabgabe): keine Auswahl mit einem Eintrag zeigen, sondern
  // direkt zum Upload. "replace" ersetzt diesen Verlaufseintrag, damit "Zurück" im Browser nicht
  // wieder hier landet und erneut weiterleitet; der Zurück-Link der Upload-Seite zeigt in diesem
  // Fall auf die Abgabenliste (siehe [elementRef]/page.tsx).
  if (elements.length === 1) {
    redirect(`/${linkToken}/${assignmentSlug}/${encodeURIComponent(elements[0].element_ref)}`, RedirectType.replace);
  }
  const t = await getTranslations("abgabebox.elements");

  return (
    <div className="box-step">
      <div className="box-step-head">
        <Link href={`/${linkToken}`} className="back-link">
          {t("backToAssignments")}
        </Link>
        <h1>{assignment.title}</h1>
        {assignment.description ? <p className="box-step-desc">{assignment.description}</p> : null}
        <p className="muted">{t("hint")}</p>
      </div>

      {elements.length === 0 ? (
        <div className="card">
          <p className="muted muted-flush">{t("empty")}</p>
        </div>
      ) : (
        <div className="element-list">
          {elements.map((element, i) => (
            <Link
              key={element.element_ref}
              className="element-row"
              href={`/${linkToken}/${assignmentSlug}/${element.element_ref}`}
            >
              <span className={`card-dot card-dot-${i % COLORS}`} aria-hidden="true" />
              <span className="element-body">
                <span className="element-label">{element.label}</span>
                {element.window_start || element.window_end ? (
                  <span className="element-meta">
                    {element.window_start && element.window_end
                      ? `${formatDate(element.window_start)} – ${formatDate(element.window_end)}`
                      : element.window_start
                        ? t("windowFrom", { date: formatDate(element.window_start) })
                        : t("windowUntil", { date: formatDate(element.window_end) })}
                  </span>
                ) : null}
                {element.uploaded_count > 0 ? (
                  <span className="element-meta">{t("uploadedCount", { count: element.uploaded_count })}</span>
                ) : null}
              </span>
              {/* Das Backend liefert nur offene Elemente (resolve_open_elements); ein Dokument mit
                  ausgeschöpfter Dateizahl nimmt trotzdem nichts mehr an (Upload-Seite: «vollständig»). */}
              {assignment.max_files_per_element !== null && element.uploaded_count >= assignment.max_files_per_element ? (
                <span className="status-pill">{t("statusComplete")}</span>
              ) : (
                <span className="status-pill status-pill-open">{t("statusOpen")}</span>
              )}
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
