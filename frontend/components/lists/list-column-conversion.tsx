"use client";

// Umwandlung einer Listenspalte (1.17, L4; Entscheid F7): Wechselt eine gespeicherte Spalte von
// Text zu Zahl, Datum, Auswahl oder Ja/Nein (oder zurück zu Text), zeigt der Spalten-Dialog statt
// «Werte werden geleert» diese Vorschau: wie viele Werte passen, welche nicht (Beispiele) und bei
// Auswahl die Optionen aus den vorhandenen Werten. Die Vorschau schreibt nichts (POST ohne
// Schreiben); umgewandelt wird erst beim Speichern nach der Rückfrage «Abbrechen» oder
// «Umwandeln und Unpassende leeren». Teil des nachgeladenen Spalten-Dialogs.
import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { browserApiFetch } from "@/lib/api/client";
import { ColumnConversion, ColumnConversionPreview, ColumnFormState, configOf } from "@/lib/lists/save-list";

export function ListColumnConversion({
  listId,
  column,
  onChange,
}: {
  listId: string;
  column: ColumnFormState;
  onChange: (conversion: ColumnConversion | null) => void;
}) {
  const t = useTranslations("lists.conversion");
  const tTypes = useTranslations("lists.valueTypes");
  const [failed, setFailed] = useState(false);
  const target = column.value_type;
  // Einheit beeinflusst das Lesen («12 kg»); Nachkommastellen nur die Anzeige
  const unit = target === "number" ? column.unit?.trim() ?? "" : "";
  const preview = column.conversion?.target === target ? column.conversion.preview : null;

  useEffect(() => {
    let active = true;
    setFailed(false);
    onChange(null);
    const config = target === "number" ? configOf({ ...column, value_type: "number" }) : undefined;
    browserApiFetch<ColumnConversionPreview>(`/api/lists/${listId}/columns/${encodeURIComponent(column.id!)}/convert/preview`, {
      method: "POST",
      body: JSON.stringify({ value_type: target, ...(config ? { config } : {}) }),
    })
      .then((result) => {
        if (active) onChange({ target, preview: result });
      })
      .catch(() => {
        if (active) setFailed(true);
      });
    return () => {
      active = false;
    };
    // Nur Ziel und Einheit lösen eine neue Vorschau aus; onChange ändert sich bei jedem Rendern
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listId, column.id, target, unit]);

  const typeName = tTypes(target);
  if (failed) return <div className="list-column-conversion" role="status"><span className="field-error">{t("failed")}</span></div>;
  if (!preview) return <div className="list-column-conversion" role="status"><span className="muted">{t("loading")}</span></div>;
  if (preview.locked) {
    return <div className="list-column-conversion list-column-conversion-blocked" role="alert">{t("locked")}</div>;
  }
  if (preview.too_many_options) {
    return <div className="list-column-conversion list-column-conversion-blocked" role="alert">{t("tooManyOptions")}</div>;
  }
  return (
    <div className="list-column-conversion" role="status" aria-live="polite">
      <strong>{t("title", { type: typeName })}</strong>
      <div className="status-row">
        <Badge variant="success">{t("fits", { count: preview.convertible })}</Badge>
        {preview.failing ? <Badge variant="warning">{t("failing", { count: preview.failing })}</Badge> : null}
        {preview.empty ? <span className="pill">{t("empty", { count: preview.empty })}</span> : null}
      </div>
      {preview.examples.length ? (
        <ul className="list-column-conversion-examples" aria-label={t("examples")}>
          {preview.examples.map((example) => (
            <li key={example.text}>
              <span>{example.text}</span>
              <span aria-hidden="true"> → </span>
              <span className="visually-hidden">{t("becomes")}</span>
              <strong>{example.result || t("emptyResult")}</strong>
            </li>
          ))}
        </ul>
      ) : null}
      {preview.failing_examples.length ? (
        <div className="list-column-conversion-failing">
          <span className="field-help">{t("failingExamples")}</span>
          <span className="list-column-conversion-chips">
            {preview.failing_examples.map((text) => <span key={text} className="pill">{text}</span>)}
          </span>
        </div>
      ) : null}
      {target === "choice" && preview.options.length ? (
        <span className="field-help">{t("options", { count: preview.options.length, options: preview.options.slice(0, 12).join(", ") })}</span>
      ) : null}
      <span className="field-help">{preview.failing ? t("saveClears") : t("saveConverts")}</span>
    </div>
  );
}
