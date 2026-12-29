// Aufteilung der E2E-Suite auf CI-Shards (E2E_SHARD="<k>/<n>", k ab 1), je Shard ein eigener Stack.
//
// Playwrights eigenes --shard hilft hier nicht: die Projekte «tenant-wide» … «tenant-claude» hängen
// über `dependencies` an «chromium» und «tenant-import». Abhängigkeiten teilt Playwright nicht auf,
// sie liefen in jedem Shard vollständig (gemessen: --shard=3/3 enthielt alle 216 chromium-Tests,
// die anderen Shards fast nichts). Deshalb teilen wir die Spec-Dateien selbst auf und blenden die
// fremden über testIgnore aus - Projekte und Abhängigkeiten bleiben unverändert, innerhalb eines
// Stacks gilt dieselbe Reihenfolge wie ohne Shards.
//
// - Jede Spec-Datei landet in genau einem Shard (kein Test geht verloren, keiner läuft doppelt).
// - Die Specs, die den ganzen Demo-Mandanten umstellen (SERIAL_TAIL_SPECS, Projekte tenant-sessions, tenant-wide …
//   tenant-claude, dazu das Password Spraying security-spraying), laufen alle im letzten Shard - dort
//   wie bisher nach allen anderen Specs.
// - Verteilt wird gierig nach Gewicht (längste zuerst an den leichtesten Shard): gemessene Sekunden
//   aus e2e/.e2e-durations.json, sonst Anzahl test(-Aufrufe der Datei.
import fs from "node:fs";
import path from "node:path";

export const SERIAL_TAIL_SPECS = /^(feature-gating|storage-quota|storage-packages|claude-access|security-incidents-17|security-devices|known-device-relogin|session-switch-history)\.spec\.ts$/;

export type ShardSpec = { index: number; total: number };

export function parseShard(value: string | undefined): ShardSpec | null {
  const raw = (value ?? "").trim();
  if (!raw) return null;
  const match = /^(\d+)\/(\d+)$/.exec(raw);
  if (!match) throw new Error(`E2E_SHARD=${JSON.stringify(raw)}: erwartet <k>/<n>, z. B. 2/4`);
  const index = Number(match[1]);
  const total = Number(match[2]);
  if (total < 1 || index < 1 || index > total) throw new Error(`E2E_SHARD=${raw}: k muss zwischen 1 und n liegen`);
  return { index, total };
}

function weightOf(file: string, dir: string, durations: Record<string, number>): number {
  if (durations[file] !== undefined) return durations[file];
  const source = fs.readFileSync(path.join(dir, file), "utf8");
  return Math.max(1, (source.match(/\btest(\.(only|fixme|skip|slow))?\(/g) ?? []).length) * 20;
}

/** Spec-Datei -> Shard-Index (0-basiert). */
export function assignSpecs(files: string[], total: number, weights: Record<string, number>): Map<string, number> {
  const result = new Map<string, number>();
  const loads = Array.from({ length: total }, () => 0);
  const last = total - 1;
  for (const file of files.filter((f) => SERIAL_TAIL_SPECS.test(f))) {
    result.set(file, last);
    loads[last] += weights[file] ?? 1;
  }
  const rest = files.filter((f) => !SERIAL_TAIL_SPECS.test(f)).sort((a, b) => (weights[b] ?? 1) - (weights[a] ?? 1) || a.localeCompare(b));
  for (const file of rest) {
    let target = 0;
    for (let i = 1; i < total; i++) if (loads[i] < loads[target]) target = i;
    result.set(file, target);
    loads[target] += weights[file] ?? 1;
  }
  return result;
}

function shardMapping(dir: string, total: number): { files: string[]; mapping: Map<string, number> } {
  const files = fs.readdirSync(dir).filter((f) => f.endsWith(".spec.ts")).sort();
  const durationsFile = path.join(dir, ".e2e-durations.json");
  const durations: Record<string, number> = fs.existsSync(durationsFile) ? JSON.parse(fs.readFileSync(durationsFile, "utf8")) : {};
  const weights = Object.fromEntries(files.map((f) => [f, weightOf(f, dir, durations)]));
  return { files, mapping: assignSpecs(files, total, weights) };
}

/** Spec-Dateien dieses Shards (ohne Shards: alle) - z. B. für auth.setup.ts, das nur die Passkeys der
 * Specs dieses Shards anlegt (Step-up-Budget des Plattform-Admins). */
export function shardSpecFiles(dir: string, shard: ShardSpec | null): string[] {
  if (!shard || shard.total === 1) return fs.readdirSync(dir).filter((f) => f.endsWith(".spec.ts")).sort();
  const { files, mapping } = shardMapping(dir, shard.total);
  return files.filter((f) => mapping.get(f) === shard.index - 1);
}

/** Regex der Spec-Dateien, die NICHT in diesen Shard gehören (für testIgnore), oder null ohne Shards. */
export function otherShardSpecs(dir: string, shard: ShardSpec | null): RegExp | null {
  if (!shard || shard.total === 1) return null;
  const { files, mapping } = shardMapping(dir, shard.total);
  const others = files.filter((f) => mapping.get(f) !== shard.index - 1);
  if (others.length === 0) return null;
  const escaped = others.map((f) => f.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  return new RegExp(`(^|[\\\\/])(${escaped.join("|")})$`);
}
