import fs from "node:fs";
import path from "node:path";

// Katalog-Lader (nur Node: next-intl-Request, Vitest, Skripte). Ein Namespace ist entweder eine
// Datei `<namespace>.json` oder ein Ordner `<namespace>/<teil>.json`; die Teildateien eines Ordners
// werden zum Namespace tief zusammengeführt (Keys unverändert), ein doppelter Key ist ein Fehler.
// Gleiche Datei in abgabebox-frontend/i18n/load-messages.ts (check-i18n-completeness.py prüft Gleichheit).

type Json = Record<string, unknown>;

function isObject(value: unknown): value is Json {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function mergeInto(target: Json, source: Json, where: string, keyPath: string): void {
  for (const [key, value] of Object.entries(source)) {
    const here = keyPath ? `${keyPath}.${key}` : key;
    if (!(key in target)) {
      target[key] = value;
    } else if (isObject(target[key]) && isObject(value)) {
      mergeInto(target[key] as Json, value, where, here);
    } else {
      throw new Error(`Doppelter Key «${here}» in ${where}`);
    }
  }
}

export function loadNamespace(localeDir: string, namespace: string): Json {
  const file = path.join(localeDir, `${namespace}.json`);
  const folder = path.join(localeDir, namespace);
  const hasFile = fs.existsSync(file);
  const hasFolder = fs.existsSync(folder) && fs.statSync(folder).isDirectory();
  if (hasFile && hasFolder) {
    throw new Error(`Namespace «${namespace}» liegt als Datei und als Ordner vor (${localeDir})`);
  }
  if (hasFile) {
    return JSON.parse(fs.readFileSync(file, "utf-8")) as Json;
  }
  const merged: Json = {};
  const parts = fs.readdirSync(folder).filter((name) => name.endsWith(".json")).sort();
  for (const part of parts) {
    mergeInto(merged, JSON.parse(fs.readFileSync(path.join(folder, part), "utf-8")) as Json, path.join(folder, part), "");
  }
  return merged;
}

export function namespaceNames(localeDir: string): string[] {
  const names = new Set<string>();
  for (const entry of fs.readdirSync(localeDir, { withFileTypes: true })) {
    if (entry.isFile() && entry.name.endsWith(".json")) {
      names.add(entry.name.slice(0, -".json".length));
    } else if (entry.isDirectory()) {
      names.add(entry.name);
    }
  }
  return [...names].sort();
}

export function loadMessages(messagesRoot: string, locale: string): Record<string, Json> {
  const localeDir = path.join(messagesRoot, locale);
  const messages: Record<string, Json> = {};
  for (const namespace of namespaceNames(localeDir)) {
    messages[namespace] = loadNamespace(localeDir, namespace);
  }
  return messages;
}
