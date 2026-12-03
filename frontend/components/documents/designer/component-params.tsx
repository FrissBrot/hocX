"use client";

// Formular für die Parameter einer Fachkomponente (data_block), generiert aus dem JSON-Schema
// des Katalogs (GET /api/document-studio/catalog, params_schema). Referenzfelder (x-source)
// laden ihre Optionen mandantengebunden über /api/documents/sources/{source}; Felder mit
// x-widget "hidden" erscheinen nicht.

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { DateInput } from "@/components/ui/date-input";
import { SearchableMultiSelect, SearchableSelect } from "@/components/ui/searchable-select";
import { registerSessionCache } from "@/lib/session-caches";
import { fetchSourceOptions, JsonSchema, resolveSchema, SourceOption, unwrapNullable } from "@/lib/documents/api";
import { Select } from "@/components/ui/select";

type Props = {
  schema: JsonSchema;
  params: Record<string, unknown>;
  onChange: (params: Record<string, unknown>) => void;
  /** Kontext-Protokoll für Quellen, die ein Protokoll brauchen (Elemente, Blöcke). */
  protocolId?: string | null;
};

const sourceCache = new Map<string, Promise<SourceOption[]>>();
// Auswahllisten aus Mandantendaten (Listen, Protokolle, Elemente): nach Abmelden/Kontowechsel leer.
registerSessionCache(() => sourceCache.clear());

export function loadSource(source: string, protocolId?: string | null, extra?: Record<string, string>): Promise<SourceOption[]> { // i18n-ok: TypeScript-Signatur, kein UI-Text
  const key = `${source}:${protocolId ?? ""}:${JSON.stringify(extra ?? {})}`;
  if (!sourceCache.has(key)) {
    const request: Promise<SourceOption[]> = fetchSourceOptions(source, protocolId, extra).catch(() => {
      if (sourceCache.get(key) === request) sourceCache.delete(key);
      return [];
    });
    sourceCache.set(key, request);
  }
  return sourceCache.get(key)!;
}

/** Quelle mit Abhängigkeit (``x-source-param``): ``dependency`` ist der Wert des Parameters,
 * ohne ihn gibt es nichts zu wählen (z. B. Spalten erst nach der Liste). */
function useSource(source: string | undefined, protocolId?: string | null, dependency?: { name: string; value: string | null }) {
  const [options, setOptions] = useState<SourceOption[]>([]);
  const dependencyName = dependency?.name;
  const dependencyValue = dependency?.value ?? null;
  useEffect(() => {
    if (!source) return;
    let active = true;
    if (dependencyName && !dependencyValue) {
      setOptions([]);
      return;
    }
    const extra = dependencyName && dependencyValue ? { [dependencyName]: dependencyValue } : undefined;
    void loadSource(source, protocolId, extra).then((loaded) => {
      if (active) setOptions(loaded);
    });
    return () => {
      active = false;
    };
  }, [source, protocolId, dependencyName, dependencyValue]);
  return options;
}

function optionLabel(option: SourceOption) {
  return option.detail ? `${option.label} · ${option.detail}` : option.label;
}

function SourceField({ source, value, onChange, protocolId, multiple, dependency }: { source: string; value: unknown; onChange: (value: unknown) => void; protocolId?: string | null; multiple: boolean; dependency?: { name: string; value: string | null } }) {
  const t = useTranslations("documentStudio");
  const options = useSource(source, protocolId, dependency);
  if (multiple) {
    const values = Array.isArray(value) ? (value as string[]) : [];
    return (
      <SearchableMultiSelect
        options={options}
        getId={(option) => option.id}
        getLabel={optionLabel}
        values={values}
        onChange={(ids) => onChange(ids)}
        emptySelectionLabel={t("params.none")}
      />
    );
  }
  return (
    <SearchableSelect
      options={options}
      getId={(option) => option.id}
      getLabel={optionLabel}
      value={typeof value === "string" ? value : null}
      onChange={(option) => onChange(option ? option.id : null)}
      nullLabel={t("params.none")}
    />
  );
}

function enumLabel(t: ReturnType<typeof useTranslations>, value: string | number) {
  return t(`enum.${value === "" ? "none" : String(value)}`);
}

function ObjectRows({ name, itemSchema, root, value, onChange }: { name: string; itemSchema: JsonSchema; root: JsonSchema; value: unknown; onChange: (value: unknown) => void }) {
  const t = useTranslations("documentStudio");
  const rows = Array.isArray(value) ? (value as Record<string, unknown>[]) : [];
  const properties = Object.entries(resolveSchema(itemSchema, root).properties ?? {});
  function update(index: number, key: string, next: unknown) {
    onChange(rows.map((row, rowIndex) => (rowIndex === index ? { ...row, [key]: next } : row)));
  }
  return (
    <div className="studio-param-rows">
      {rows.map((row, index) => (
        <div key={index} className="studio-param-row">
          {properties.map(([key]) => (
            <input
              key={key}
              aria-label={t(`params.${key}`)}
              placeholder={t(`params.${key}`)}
              value={String(row[key] ?? "")}
              onChange={(event) => update(index, key, event.target.value)}
            />
          ))}
          <button type="button" className="button-icon-soft button-icon-soft-danger" aria-label={t("params.removeRow")} onClick={() => onChange(rows.filter((_, rowIndex) => rowIndex !== index))}>
            ✕
          </button>
        </div>
      ))}
      <button type="button" className="button-secondary button-ghost" onClick={() => onChange([...rows, Object.fromEntries(properties.map(([key]) => [key, ""]))])}>
        {t("params.addRow", { field: t(`params.${name}`) })}
      </button>
    </div>
  );
}

export function ComponentParamForm({ schema, params, onChange, protocolId }: Props) {
  const t = useTranslations("documentStudio");
  const properties = Object.entries(schema.properties ?? {});

  function set(name: string, value: unknown) {
    onChange({ ...params, [name]: value });
  }

  const contextProtocol = typeof params.protocol_id === "string" ? params.protocol_id : protocolId;

  return (
    <div className="studio-params">
      {properties.map(([name, raw]) => {
        const property = unwrapNullable(raw, schema);
        if (property["x-widget"] === "hidden" || raw["x-widget"] === "hidden") return null;
        const value = params[name] ?? (raw.default as unknown) ?? null;
        const label = t(`params.${name}`);
        const source = property["x-source"] ?? raw["x-source"] ?? property.items?.["x-source"];
        const sourceParam = property["x-source-param"] ?? raw["x-source-param"] ?? property.items?.["x-source-param"];
        const dependency = sourceParam ? { name: sourceParam, value: typeof params[sourceParam] === "string" && params[sourceParam] ? (params[sourceParam] as string) : null } : undefined;

        if (property.type === "boolean") {
          return (
            <label key={name} className="studio-inline-check">
              <input type="checkbox" checked={Boolean(value)} onChange={(event) => set(name, event.target.checked)} />
              <span>{label}</span>
            </label>
          );
        }

        let control: React.ReactNode;
        if (property.type === "array") {
          const items = resolveSchema(property.items ?? {}, schema);
          if (source) {
            control = <SourceField source={source} value={value} onChange={(next) => set(name, next)} protocolId={contextProtocol} multiple dependency={dependency} />;
          } else if (items.enum) {
            const selected = Array.isArray(value) ? (value as string[]) : [];
            control = (
              <div className="studio-param-checks">
                {items.enum.map((option) => (
                  <label key={String(option)} className="studio-inline-check">
                    <input
                      type="checkbox"
                      checked={selected.includes(String(option))}
                      onChange={(event) =>
                        set(name, event.target.checked ? [...selected, String(option)] : selected.filter((entry) => entry !== String(option)))
                      }
                    />
                    <span>{enumLabel(t, option)}</span>
                  </label>
                ))}
              </div>
            );
          } else if (items.properties) {
            control = <ObjectRows name={name} itemSchema={property.items ?? {}} root={schema} value={value} onChange={(next) => set(name, next)} />;
          } else if (items.type === "array") {
            // Tabellenzeilen: eine Zeile pro Eintrag, Zellen mit ";" getrennt
            const rows = Array.isArray(value) ? (value as string[][]) : [];
            control = (
              <textarea
                rows={5}
                value={rows.map((row) => row.join("; ")).join("\n")}
                onChange={(event) => set(name, event.target.value.split("\n").filter((line) => line.trim()).map((line) => line.split(";").map((cell) => cell.trim())))}
              />
            );
          } else {
            const lines = Array.isArray(value) ? (value as string[]) : [];
            control = <textarea rows={4} value={lines.join("\n")} onChange={(event) => set(name, event.target.value.split("\n").filter((line) => line.trim()))} />;
          }
        } else if (source) {
          control = <SourceField source={source} value={value} onChange={(next) => set(name, next)} protocolId={contextProtocol} multiple={false} dependency={dependency} />;
        } else if (property.enum) {
          control = (
            <Select value={String(value ?? "")} onChange={(event) => set(name, typeof property.enum?.[0] === "number" ? Number(event.target.value) : event.target.value)}>
              {property.enum.map((option) => (
                <option key={String(option)} value={String(option)}>
                  {enumLabel(t, option)}
                </option>
              ))}
            </Select>
          );
        } else if (property.format === "date") {
          control = <DateInput value={typeof value === "string" ? value : ""} onChange={(next) => set(name, next || null)} />;
        } else if (property.type === "integer" || property.type === "number") {
          control = (
            <input
              type="number"
              min={property.minimum}
              max={property.maximum}
              value={value === null || value === undefined ? "" : String(value)}
              onChange={(event) => set(name, event.target.value === "" ? null : Number(event.target.value))}
            />
          );
        } else if (property["x-widget"] === "markdown") {
          control = <textarea rows={6} value={String(value ?? "")} onChange={(event) => set(name, event.target.value)} />;
        } else {
          control = <input value={String(value ?? "")} maxLength={property.maxLength} onChange={(event) => set(name, event.target.value || null)} />;
        }

        return (
          <div key={name} className="field-stack">
            <span className="field-label">{label}</span>
            {control}
          </div>
        );
      })}
    </div>
  );
}
