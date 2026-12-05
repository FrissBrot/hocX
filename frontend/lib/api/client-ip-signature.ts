// Signierte Client-Adresse für serverseitige Backend-Aufrufe (1.13, RUNBOOK §38, Security-Review M1).
//
// Ruft der Next.js-Server das Backend direkt über INTERNAL_API_URL auf (Server-Components, proxy.ts),
// sieht das Backend nur den Frontend-Container als Quelle - Sitzungsort-Überwachung und Ratelimits
// greifen dann nicht. Deshalb reicht der Server die X-Forwarded-For-Kette seines eigenen Requests
// (von Traefik gesetzt) im Header X-Hocx-Client-IP weiter, mit HMAC-SHA256 signiert in
// X-Hocx-Client-IP-Sig ("v1:<unix-zeit>:<hex>") über Version, Zeit, Methode, Pfad und Kette.
// Das Backend (backend/app/core/client_ip.py) nimmt sie nur mit gültiger, frischer Signatur und nur
// vom Dienst frontend an; sonst gilt alles wie bisher. Ohne Secret (CLIENT_IP_SIGNING_SECRET bzw.
// CLIENT_IP_SIGNING_SECRET_FILE) oder ohne Kette werden keine Header gesetzt.
//
// Nur serverseitig verwenden (node:crypto, node:fs). Header und Secret nie loggen.

import { createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import { isIP } from "node:net";

export const CLIENT_IP_HEADER = "x-hocx-client-ip";
export const CLIENT_IP_SIGNATURE_HEADER = "x-hocx-client-ip-sig";
const SIGNATURE_VERSION = "v1";
// Gleiche Grenzen wie das Backend (MIN_SECRET_LENGTH, MAX_CHAIN_HOPS, MAX_CHAIN_LENGTH)
const MIN_SECRET_LENGTH = 32;
const MAX_CHAIN_HOPS = 16;
const MAX_CHAIN_LENGTH = 1024;

let cachedSecret: string | null | undefined;

/** Secret aus der Umgebung bzw. Secret-Datei (einmal je Prozess gelesen); null = Funktion aus. */
export function clientIpSigningSecret(env: NodeJS.ProcessEnv = process.env): string | null {
  if (env === process.env && cachedSecret !== undefined) return cachedSecret;
  let secret = env.CLIENT_IP_SIGNING_SECRET ?? "";
  const file = env.CLIENT_IP_SIGNING_SECRET_FILE;
  if (!secret && file) {
    try {
      secret = readFileSync(file, "utf8").replace(/[\r\n]+$/, "");
    } catch {
      secret = "";
    }
  }
  const result = secret.length >= MIN_SECRET_LENGTH ? secret : null;
  if (env === process.env) cachedSecret = result;
  return result;
}

/** Nur für Tests: zwischengespeichertes Secret verwerfen. */
export function resetClientIpSigningSecretCache(): void {
  cachedSecret = undefined;
}

/** X-Forwarded-For-Kette des eingehenden Requests, bereinigt (nur gültige Adressen, Grenzen wie im
 * Backend) - null, wenn keine brauchbare Kette vorliegt. */
export function forwardedChain(incoming: Pick<Headers, "get">): string | null {
  const raw = incoming.get("x-forwarded-for");
  if (!raw) return null;
  const hops = raw
    .split(",")
    .map((hop) => hop.trim())
    .filter((hop) => hop !== "");
  if (hops.length === 0 || hops.length > MAX_CHAIN_HOPS) return null;
  if (!hops.every((hop) => isIP(hop) !== 0)) return null;
  const chain = hops.join(",");
  return chain.length <= MAX_CHAIN_LENGTH ? chain : null;
}

/** Signierter Inhalt - identisch zu client_ip_signature_payload im Backend. */
export function signaturePayload(timestamp: number, method: string, path: string, chain: string): string {
  return `hocx-client-ip\n${SIGNATURE_VERSION}\n${timestamp}\n${method.toUpperCase()}\n${path}\n${chain}`;
}

export function signClientIp(secret: string, timestamp: number, method: string, path: string, chain: string): string {
  const digest = createHmac("sha256", secret).update(signaturePayload(timestamp, method, path, chain)).digest("hex");
  return `${SIGNATURE_VERSION}:${timestamp}:${digest}`;
}

/** Pfad, wie ihn das Backend sieht (raw_path: prozentkodiert, ohne Query). */
export function backendRequestPath(path: string, baseUrl: string): string {
  return new URL(path, baseUrl).pathname;
}

/** Header für einen serverseitigen Backend-Aufruf; {} ohne Secret oder ohne Kette. */
export function clientIpHeaders(
  incoming: Pick<Headers, "get">,
  method: string,
  path: string,
  baseUrl: string,
  options: { secret?: string | null; now?: number } = {}
): Record<string, string> {
  const secret = options.secret === undefined ? clientIpSigningSecret() : options.secret;
  if (!secret) return {};
  const chain = forwardedChain(incoming);
  if (!chain) return {};
  let requestPath: string;
  try {
    requestPath = backendRequestPath(path, baseUrl);
  } catch {
    return {};
  }
  const timestamp = Math.floor((options.now ?? Date.now()) / 1000);
  return {
    [CLIENT_IP_HEADER]: chain,
    [CLIENT_IP_SIGNATURE_HEADER]: signClientIp(secret, timestamp, method, requestPath, chain)
  };
}
