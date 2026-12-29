"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";

import { IMPORT_FIELDS, IMPORT_MAX_ROWS, guessMapping, parseCsv, rowValues, type ImportField } from "./partner-csv";
import type { PartnerRole, PartnerSimilar } from "./partner-types";
import { usePartnerError } from "./partner-ui";

type Row = { index: number; values: Record<ImportField, string>; similar: PartnerSimilar[] | null; include: boolean; result?: "ok" | string };
const MAX_FILE_BYTES = 2 * 1024 * 1024;


/** Dialog L «Kunden aus CSV importieren» (Brief Nr. 71): Datei wählen, Spalten zuordnen, Vorschau mit
 * Dubletten-Hinweis je Zeile («ähnlich: …» – überspringen oder trotzdem anlegen), dann anlegen. Importiert
 * Firmen mit der gewählten Rolle; jede Zeile prüft das Backend wie beim Anlegen von Hand. */
export function PartnerImportModal({ onClose, onDone }: { onClose: () => void; onDone: (count: number) => void }) {
  const t = useTranslations("partners");
  const errorText = usePartnerError();
  const showToast = useToast();
  const [headers, setHeaders] = useState<string[] | null>(null);
  const [data, setData] = useState<string[][]>([]);
  const [mapping, setMapping] = useState<Record<ImportField, number> | null>(null);
  const [rows, setRows] = useState<Row[] | null>(null);
  const [role, setRole] = useState<PartnerRole>("customer");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function readFile(file: File | undefined) {
    setError(null);
    setRows(null);
    if (!file) return;
    if (file.size > MAX_FILE_BYTES) { setError(t("import.tooLarge")); return; }
    const parsed = parseCsv(await file.text());
    if (parsed.length < 2) { setError(t("import.empty")); return; }
    if (parsed.length - 1 > IMPORT_MAX_ROWS) { setError(t("import.tooMany", { max: IMPORT_MAX_ROWS })); return; }
    setHeaders(parsed[0]);
    setData(parsed.slice(1));
    setMapping(guessMapping(parsed[0]));
  }

  async function preview() {
    if (!mapping) return;
    setBusy(true);
    const built: Row[] = data.map((cells, index) => ({
      index,
      values: rowValues(cells, mapping),
      similar: null,
      include: true,
    })).filter((row) => row.values.name);
    for (const row of built) {
      try {
        const result = await browserApiFetch<{ items: PartnerSimilar[] }>("/api/partners/similar", {
          method: "POST", body: JSON.stringify({ name: row.values.name, postal_code: row.values.postal_code || null }),
        });
        row.similar = result.items;
        row.include = result.items.length === 0;
      } catch {
        row.similar = [];
      }
    }
    setRows(built);
    setBusy(false);
  }

  async function run() {
    if (!rows) return;
    setBusy(true);
    let created = 0;
    const next = [...rows];
    for (const row of next) {
      if (!row.include || row.result === "ok") continue;
      const v = row.values;
      try {
        await browserApiFetch("/api/partners", {
          method: "POST",
          body: JSON.stringify({
            kind: "organization", roles: [role], name: v.name, street: v.street || null, building_number: v.building_number || null,
            postal_code: v.postal_code || null, town: v.town || null, country: (v.country || "CH").toUpperCase(), email: v.email || null,
          }),
        });
        row.result = "ok";
        created += 1;
      } catch (err) {
        row.result = errorText(err);
      }
      setRows([...next]);
    }
    setBusy(false);
    showToast(t("import.done", { count: created }), created ? "success" : "info");
    if (next.every((row) => !row.include || row.result === "ok")) onDone(created);
  }

  const chosen = rows?.filter((row) => row.include && row.result !== "ok").length ?? 0;
  return (
    <Modal
      open
      size="l"
      title={t("import.title")}
      description={t("import.lead")}
      onClose={onClose}
      footer={
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>{t("form.cancel")}</button>
          {rows === null ? (
            <button type="button" className="button-primary" disabled={!mapping || mapping.name < 0 || busy} onClick={() => void preview()} data-testid="partner-import-preview">
              {busy ? t("form.loading") : t("import.preview")}
            </button>
          ) : (
            <button type="button" className="button-primary" disabled={busy || chosen === 0} onClick={() => void run()} data-testid="partner-import-run">
              {t("import.run", { count: chosen })}
            </button>
          )}
        </div>
      }
    >
      <div className="partner-form">
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <label className="field-stack">
          <span className="field-label">{t("import.file")}</span>
          <input type="file" accept=".csv,text/csv" onChange={(e) => void readFile(e.target.files?.[0])} data-testid="partner-import-file" />
          <span className="field-help">{t("import.fileHelp", { max: IMPORT_MAX_ROWS })}</span>
        </label>
        {headers && mapping && rows === null ? (
          <fieldset className="partner-form-section">
            <legend className="partner-form-heading">{t("import.mapping")}</legend>
            <div className="partner-import-mapping">
              {IMPORT_FIELDS.map((field) => (
                <label key={field} className="field-stack">
                  <span className="field-label">{t(`import.fields.${field}`)}</span>
                  <Select value={String(mapping[field])} onChange={(e) => setMapping({ ...mapping, [field]: Number(e.target.value) })}>
                    <option value="-1">{t("import.none")}</option>
                    {headers.map((header, index) => <option key={`${field}-${index}`} value={String(index)}>{header || t("import.column", { n: index + 1 })}</option>)}
                  </Select>
                </label>
              ))}
              <label className="field-stack">
                <span className="field-label">{t("import.role")}</span>
                <Select value={role} onChange={(e) => setRole(e.target.value as PartnerRole)}>
                  {(["customer", "debtor", "supplier", "creditor"] as PartnerRole[]).map((r) => <option key={r} value={r}>{t(`roles.${r}`)}</option>)}
                </Select>
              </label>
            </div>
            {mapping.name < 0 ? <p className="field-help">{t("import.nameRequired")}</p> : null}
          </fieldset>
        ) : null}
        {rows ? (
          <ul className="partner-rows" aria-label={t("import.previewLabel")}>
            {rows.map((row) => (
              <li key={row.index} className="partner-row" data-testid="partner-import-row">
                <label className="checkbox-row partner-role-option">
                  <input type="checkbox" checked={row.include} disabled={row.result === "ok"}
                    onChange={(e) => setRows((current) => (current ?? []).map((r) => (r.index === row.index ? { ...r, include: e.target.checked } : r)))} />
                  <span>
                    <strong>{row.values.name}</strong>
                    <span className="muted">{[row.values.street, row.values.building_number].filter(Boolean).join(" ")} {[row.values.postal_code, row.values.town].filter(Boolean).join(" ")}</span>
                    {row.similar && row.similar.length ? (
                      <span className="field-help partner-import-similar">
                        {t("import.similar", { name: row.similar[0].town ? `${row.similar[0].display_name}, ${row.similar[0].town}` : row.similar[0].display_name })}
                      </span>
                    ) : null}
                    {row.result && row.result !== "ok" ? <span className="field-error">{row.result}</span> : null}
                    {row.result === "ok" ? <span className="muted">{t("import.created")}</span> : null}
                  </span>
                </label>
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    </Modal>
  );
}
